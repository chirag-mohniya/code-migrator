from packs.java_spring import JavaSpring
from packs.python_fastapi import PythonFastAPI

SOURCES = {p.id: p for p in [PythonFastAPI()]}
TARGETS = {p.id: p for p in [JavaSpring()]}
