import json
import shutil

import pytest
from assistant.tools.code_executor import run_source


@pytest.mark.parametrize("filename,source,tool", [
    ("hello.py", "print(42)", None),
    ("Main.java", "package example; public class Main {public static void main(String[] a){System.out.println(42);}}", "javac"),
    ("hello.js", "console.log(42)", "node"),
    ("hello.c", '#include <stdio.h>\nint main(){puts("42");}', "gcc"),
    ("hello.cpp", '#include <iostream>\nint main(){std::cout<<42;}', "g++"),
])
def test_source(tmp_path, filename, source, tool):
    path = tmp_path / filename
    path.write_text(source)
    result = run_source(path)
    if tool and not shutil.which(tool):
        assert result.startswith("Error: Missing")
    else:
        assert json.loads(result)[-1]["stdout"].strip() == "42"
