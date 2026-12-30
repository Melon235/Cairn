"""Freeze the revised reader, installed client, development replay and grading code."""

from cloud.codex.p21.core import exact

from . import run

READER = "7687e27a54aab6c41b46fc5a8d651e1c3475d617d550d9b3d7bc8b0c8eda18c1"
LAB = "e6af3870ed4a8259a3ea9677c6ca0e4322bf55794bd6749041ee0fab09effea8"
GRADER = "760d0ab654aef96e3c278e569635ac7503f2d3355fb853008d8a50fff1150ab3"
DEVELOPMENT = "78c8e0fd52bd47849a48b32797737cab5fc018952aa6d95c18d7048b3f06d3c5"
SMOKE = "5b5dc4a1fb6790296fc8f3e60ec4797c8a58fe9d458377b74b82eb90937069a9"
IMAGE = dict(
    entries=3566,
    sha256="fe54dbf50ca775e6da040398874952f1818224469f0f079f24b16901692e5402",
    wheel="cf522e9443b70f451be138e03748c6b9dd4d9f8fc56e92a25371c89a82ee4779",
)


def verify():
    exact(run.source(), READER)
    exact(run.identity(), LAB)
    exact(run.assessment(), GRADER)
