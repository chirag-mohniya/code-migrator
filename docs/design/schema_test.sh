#!/bin/bash
# Loads schema.sql into a throwaway PostgreSQL cluster and checks its rules.
set -euo pipefail
export LC_ALL=${LC_ALL:-en_US.UTF-8}   # macOS: PostgreSQL will not start without a valid locale
B=${PG_BIN:-/opt/homebrew/opt/postgresql@17/bin}
HERE=$(cd "$(dirname "$0")" && pwd)
D=$(mktemp -d /tmp/cmpg.XXXX)
trap '"$B/pg_ctl" -D "$D/db" -m immediate stop >/dev/null 2>&1 || true; rm -rf "$D"' EXIT
"$B/initdb" -D "$D/db" -U postgres -A trust >/dev/null
"$B/pg_ctl" -D "$D/db" -o "-c listen_addresses='' -k $D" -l "$D/log" -w start >/dev/null || { cat "$D/log"; exit 1; }
q() { "$B/psql" -h "$D" -U postgres -d postgres -v ON_ERROR_STOP=1 -qAt "$@"; }
pass=0; fail=0
is()  { if [ "$2" = "$3" ]; then pass=$((pass+1)); echo "ok   $1"; else fail=$((fail+1)); echo "FAIL $1: got '$2', want '$3'"; fi; }
no()  { local e; if e=$(q -c "$2" 2>&1); then fail=$((fail+1)); echo "FAIL $1: was allowed"
        elif [[ "$e" == *"$3"* ]]; then pass=$((pass+1)); echo "ok   $1"; else fail=$((fail+1)); echo "FAIL $1: $e"; fi; }
# load as a normal owner, as in production: a superuser would skip the access rules
q -c "CREATE EXTENSION vector; CREATE ROLE cm_owner LOGIN CREATEROLE; GRANT ALL ON SCHEMA public TO cm_owner; ALTER SCHEMA public OWNER TO cm_owner"
"$B/psql" -h "$D" -U cm_owner -d postgres -v ON_ERROR_STOP=1 -qAt -f "$HERE/schema.sql" 2>&1 | grep -v 'already exists, skipping' || true
A=00000000-0000-0000-0000-00000000000a; Z=00000000-0000-0000-0000-00000000000b
q <<SQL
INSERT INTO users(id,email,password_hash) VALUES ('$A','a@example.com','x'),('$Z','b@example.com','x');
INSERT INTO connections(id,user_id,kind,provider,label,last_four,ciphertext,nonce,wrapped_key)
 SELECT i::uuid,u::uuid,k,p,'l','1234','c','n','w' FROM (VALUES
 ('10000000-0000-0000-0000-000000000001','$A','git','github'),('10000000-0000-0000-0000-000000000002','$A','ai','anthropic'),
 ('20000000-0000-0000-0000-000000000001','$Z','git','github'),('20000000-0000-0000-0000-000000000002','$Z','ai','anthropic')) v(i,u,k,p);
SQL
mig() { echo "INSERT INTO migrations(id,user_id,source_git_id,ai_id,source_repo,source_branch,target_pack,target_format,model,rights_confirmed_on) VALUES ('$1','$2','$3','$4','r','main','${5:-java-spring}','api','m',now())"; }
MA=a0000000-0000-0000-0000-000000000001; MZ=b0000000-0000-0000-0000-000000000001
q -c "$(mig $MA $A 10000000-0000-0000-0000-000000000001 10000000-0000-0000-0000-000000000002)"
q -c "$(mig $MZ $Z 20000000-0000-0000-0000-000000000001 20000000-0000-0000-0000-000000000002 some-new-language)"
is "any target language is accepted" "$(q -c "SELECT target_pack FROM migrations WHERE id='$MZ'")" some-new-language
no "cannot use another user's key" "$(mig a0000000-0000-0000-0000-000000000009 $A 10000000-0000-0000-0000-000000000001 20000000-0000-0000-0000-000000000002)" "foreign key"
as() { echo "SET ROLE $1; SET app.user_id='$2'; $3"; }
is "a user sees only their migrations" "$(q -c "$(as cm_api $A 'SELECT count(*) FROM migrations')")" 1
is "worker is also limited to one user" "$(q -c "$(as cm_worker $A 'SELECT count(*) FROM connections')")" 2
is "no user set means no rows" "$(q -c "SET ROLE cm_api; SELECT count(*) FROM migrations")" 0
is "cannot update another user's row" "$(q -c "$(as cm_api $A "WITH u AS (UPDATE migrations SET error='x' WHERE id='$MZ' RETURNING 1) SELECT count(*) FROM u")")" 0
no "cannot insert a row for another user" "$(as cm_api $A "INSERT INTO jobs(migration_id,user_id,kind) VALUES ('$MZ','$Z','start')")" "row-level security"
q -c "$(as cm_api $A "INSERT INTO jobs(migration_id,user_id,kind) VALUES ('$MA','$A','start')")"
no "one active job per migration" "INSERT INTO jobs(migration_id,user_id,kind) VALUES ('$MA','$A','resume')" "jobs_one_active_idx"
no "api cannot claim jobs" "SET ROLE cm_api; SELECT * FROM claim_job()" "permission denied"
is "worker claims a job" "$(q -c "SET ROLE cm_worker; SELECT migration_id FROM claim_job()")" $MA
is "claimed job is not given twice" "$(q -c "SET ROLE cm_worker; SELECT count(*) FROM claim_job()")" 0
q -c "UPDATE jobs SET leased_until=now()-interval '1 s'"
is "crashed worker's job is reclaimed" "$(q -c "SET ROLE cm_worker; SELECT migration_id FROM claim_job()")" $MA
q -c "UPDATE jobs SET leased_until=now()-interval '1 s', attempts=3"
is "job stops after 3 attempts" "$(q -c "SET ROLE cm_worker; SELECT count(*) FROM claim_job()")$(q -c "SELECT state FROM jobs")" 0dead
no "cannot complete without full/partial outcome" "UPDATE migrations SET status='completed' WHERE id='$MA'" "check constraint"
no "check cannot pass without evidence" "INSERT INTO checks(migration_id,user_id,name,request,result) VALUES ('$MA','$A','c','{}','match')" "check constraint"
no "removing a key must wipe the secret" "UPDATE connections SET removed_on=now() WHERE id='10000000-0000-0000-0000-000000000001'" "check constraint"
q -c "UPDATE connections SET removed_on=now(),ciphertext=NULL,nonce=NULL,wrapped_key=NULL WHERE id='10000000-0000-0000-0000-000000000001'"
is "history survives key removal" "$(q -c "SELECT count(*) FROM migrations WHERE id='$MA'")" 1
q <<SQL
INSERT INTO source_files(id,migration_id,user_id,path,line_count,content) VALUES ('f0000000-0000-0000-0000-000000000001','$MA','$A','a.py',1,'x');
INSERT INTO symbols(migration_id,user_id,file_id,kind,name,start_line,end_line,code,embedding)
 SELECT '$MA','$A','f0000000-0000-0000-0000-000000000001','function',n,1,1,'def '||n,array_fill(v,ARRAY[384])::vector FROM (VALUES ('create_booking',1.0),('cancel_booking',-1.0)) t(n,v);
SQL
is "keyword search finds a symbol" "$(q -c "SELECT name FROM symbols WHERE search @@ to_tsquery('simple','create_booking')")" create_booking
is "vector search ranks the nearest" "$(q -c "SELECT name FROM symbols ORDER BY embedding <=> array_fill(-0.9,ARRAY[384])::vector LIMIT 1")" cancel_booking
C="INSERT INTO connections(user_id,kind,provider,label,last_four,ciphertext,nonce,wrapped_key,base_url,default_model,input_usd_per_mtok,output_usd_per_mtok) VALUES ('$A','ai'"
q -c "$C,'some-new-ai','l','1234','c','n','w',NULL,'m',NULL,NULL)"
is "any AI provider is accepted" "$(q -c "SELECT count(*) FROM connections WHERE provider='some-new-ai'")" 1
no "custom AI needs a price" "$C,'custom','l','1234','c','n','w','https://ai.example.com/v1','m',NULL,NULL)" "check constraint"
q -c "$C,'custom','local','','c','n','w','http://localhost:11434/v1','m',0,0)"
is "a free local model is accepted" "$(q -c "SELECT count(*) FROM connections WHERE provider='custom'")" 1
no "same email cannot register twice" "INSERT INTO users(email,password_hash) VALUES ('A@Example.com','x')" "users_email_key"
K=c0000000-0000-0000-0000-000000000001
I="INSERT INTO migrations(user_id,source_git_id,ai_id,source_repo,source_branch,target_pack,target_format,model,rights_confirmed_on,idempotency_key) VALUES ('$Z','20000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000002','r','main','go','api','m',now(),'$K')"
q -c "$I"
no "double click starts one migration" "$I" "idempotency_key"
R="SELECT reserve_ai_call('$MZ','translate','m',12) IS NOT NULL"
is "AI call within the limit is reserved" "$(q -c "$(as cm_worker $Z "$R")")" t
is "AI call past the limit is refused" "$(q -c "$(as cm_worker $Z "$R")")" f
q -c "UPDATE ai_calls SET cost_usd=2 WHERE migration_id='$MZ'"
( q -c "$(as cm_worker $Z "$R")" >"$D/r1" & q -c "$(as cm_worker $Z "$R")" >"$D/r2" & wait )
is "parallel AI calls cannot overspend together" "$(cat "$D/r1" "$D/r2" | sort | tr -d '\n')" ft
q -c "UPDATE jobs SET state='leased',attempts=2,leased_until=now()"
H="WITH u AS (UPDATE jobs SET leased_until=now()+interval '2 min' WHERE migration_id='$MA' AND state='leased' AND attempts=1 RETURNING 1) SELECT count(*) FROM u"
is "an old worker cannot renew a reassigned job" "$(q -c "$(as cm_worker $A "$H")")" 0
# approvals: the worker asks, the user answers once
ask() { echo "INSERT INTO approvals(migration_id,user_id,gate,subject_hash) VALUES ('$MZ','$Z','$1','h')"; }
ans() { as cm_api $Z "UPDATE approvals SET status='$1',comment='${2:-}' WHERE migration_id='$MZ' AND ${3:-status='pending'}"; }
no "api cannot create its own approval request" "$(as cm_api $Z "$(ask plan)")" "permission denied"
no "worker cannot approve for the user" "$(as cm_worker $Z "UPDATE approvals SET status='approved'")" "permission denied"
no "worker cannot insert an approved request" "$(as cm_worker $Z "INSERT INTO approvals(migration_id,user_id,gate,subject_hash,status) VALUES ('$MZ','$Z','plan','h','approved')")" "permission denied"
q -c "$(as cm_worker $Z "$(ask plan)")"
no "one open request per migration" "$(as cm_worker $Z "$(ask push)")" "approvals_one_pending_idx"
is "dashboard shows the open request" "$(q -c "$(as cm_api $Z "SELECT plan_decision, waiting_since IS NOT NULL FROM migration_dashboard WHERE id='$MZ'")")" "pending|t"
q -c "$(ans approved)"
is "approval keeps status and both dates" "$(q -c "SELECT status, created_on IS NOT NULL, decided_on IS NOT NULL FROM approvals WHERE migration_id='$MZ'")" "approved|t|t"
no "a decision cannot be changed later" "$(ans rejected x "gate='plan'")" "already decided"
q -c "$(as cm_worker $Z "$(ask push)")"
q -c "$(ans rejected secret-comment); UPDATE migrations SET status='rejected' WHERE id='$MZ'"
L() { q -c "SELECT string_agg($1, ',' ORDER BY id) FROM audit_log WHERE $2"; }
is "audit has every request and decision in order" "$(L "actor||' '||action||' '||(details->>'gate')" "entity='approvals'")" "worker approval.requested plan,user approval.approved plan,worker approval.requested push,user approval.rejected push"
is "audit has old and new status" "$(L "old_status||'>'||new_status" "action='migration.status_changed'")" "queued>rejected"
is "comments are not copied into the audit" "$(q -c "SELECT count(*) FROM audit_log a WHERE a::text LIKE '%secret-comment%'")" 0
is "dashboard shows decision, status and cost" "$(q -c "$(as cm_api $Z "SELECT plan_decision,push_decision,status,waiting_since IS NULL,cost_usd FROM migration_dashboard WHERE id='$MZ'")")" "approved|rejected|rejected|t|2.0000"
is "dashboard hides other users" "$(q -c "$(as cm_api $Z "SELECT count(*) FROM migration_dashboard WHERE user_id<>'$Z'")")" 0
is "audit hides other users" "$(q -c "$(as cm_api $Z "SELECT count(*) FILTER (WHERE user_id='$Z')>0, count(*) FILTER (WHERE user_id IS DISTINCT FROM '$Z') FROM audit_log")")" "t|0"
no "app cannot edit the audit" "$(as cm_api $Z "UPDATE audit_log SET action='x'")" "permission denied"
no "app cannot delete from the audit" "$(as cm_api $Z "DELETE FROM audit_log")" "permission denied"
no "app cannot add a fake audit entry" "$(as cm_api $Z "INSERT INTO audit_log(user_id,actor,action,entity) VALUES ('$Z','user','x','x')")" "permission denied"
no "worker cannot edit the audit" "$(as cm_worker $Z "DELETE FROM audit_log")" "permission denied"
is "rolled-back change leaves no audit entry" "$(q -c "BEGIN; UPDATE migrations SET status='failed' WHERE id='$MZ'; ROLLBACK" -c "SELECT count(*) FROM audit_log WHERE new_status='failed'")" 0
q -c "$(as cm_api $Z "UPDATE migrations SET spend_limit_usd=30 WHERE id='$MZ'")"
is "spending limit change is recorded" "$(L "actor||(details->>'from')||'>'||(details->>'to')" "action='migration.spend_limit_changed'")" "user20.0000>30.0000"
is "updated_on is set by the database" "$(q -c "SELECT updated_on > created_on FROM migrations WHERE id='$MZ'")" t
is "removed key is recorded with its status" "$(L "old_status||'>'||new_status" "action='connection.removed'")" "active>removed"
q -c "SET ROLE cm_api; INSERT INTO sessions VALUES ('s1','$Z',now(),now()+interval '1 day'),('s2','$Z',now()-interval '2 days',now()-interval '1 day'); DELETE FROM sessions WHERE token_hash='s1'; DELETE FROM sessions WHERE token_hash='s2'"
is "login and logout are recorded, cleanup is not" "$(L action "entity='sessions'")" "user.logged_in,user.logged_in,user.logged_out"
OLD=$(q -c "SELECT count(*) FROM audit_log WHERE user_id='$A'")
q -c "$(as cm_api $A "DELETE FROM users WHERE id='$A'")"
is "audit survives account deletion, without the user" "$(q -c "SELECT count(*) FILTER (WHERE user_id='$A'), count(*) FILTER (WHERE user_id IS NULL)-$OLD, count(*) FILTER (WHERE action='user.deleted') FROM audit_log")" "0|1|1"
is "deleting an account removes its data" "$(q -c "SELECT (SELECT count(*) FROM migrations WHERE user_id='$A')+(SELECT count(*) FROM symbols)+(SELECT count(*) FROM connections WHERE user_id='$A')")" 0
echo "$pass passed, $fail failed"; [ $fail = 0 ]
