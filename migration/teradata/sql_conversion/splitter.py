"""Divide scripts Teradata/BTEQ em unidades (comando BTEQ ou statement SQL) com número de linha.

Regex de ``;`` não basta: macros têm ``;`` dentro de parênteses, procedures têm ``;`` dentro
de BEGIN...END, strings e comentários podem conter ``;``. O splitter rastreia aspas,
comentários, profundidade de parênteses e blocos procedurais.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# BEGIN e CASE abrem blocos fechados por END; END IF/WHILE/LOOP/FOR/REPEAT fecham estruturas
# de controle que não abriram bloco aqui, então não decrementam.
_OPENERS = {"BEGIN", "CASE"}
_CONTROL_END = re.compile(r"\s+(?:IF|WHILE|LOOP|FOR|REPEAT)\b", re.I)
_WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")


@dataclass(frozen=True)
class Unit:
    kind: str          # "bteq" | "sql"
    text: str
    line: int          # linha (1-based) onde a unidade começa


def split_script(script: str) -> list[Unit]:
    units: list[Unit] = []
    buffer: list[str] = []
    start_line = 1
    line = 1
    i = 0
    n = len(script)
    paren = 0
    block = 0
    in_proc = False
    last_word = ""
    head: list[str] = []

    def flush() -> None:
        nonlocal buffer, paren, block, in_proc, last_word, head, start_line
        text = "".join(buffer).strip()
        if text and not _only_comments(text):
            units.append(Unit("sql", text, start_line))
        buffer, paren, block, in_proc, last_word, head = [], 0, 0, False, "", []
        start_line = line

    at_line_start = True
    while i < n:
        ch = script[i]
        if at_line_start and not "".join(buffer).strip():
            # Comando BTEQ: ponto no início da linha, termina no fim da linha.
            stripped = script[i:].lstrip(" \t")
            if stripped.startswith(".") and len(stripped) > 1 and stripped[1].isalpha():
                end = script.find("\n", i)
                end = n if end == -1 else end
                text = script[i:end].strip()
                units.append(Unit("bteq", text.rstrip(";").strip(), line))
                buffer = []
                i = end
                continue
            if not "".join(buffer).strip():
                start_line = line
        at_line_start = False
        if ch == "\n":
            line += 1
            at_line_start = True
            buffer.append(ch)
            i += 1
            continue
        if script.startswith("--", i):
            end = script.find("\n", i)
            end = n if end == -1 else end
            buffer.append(script[i:end])
            i = end
            continue
        if script.startswith("/*", i):
            end = script.find("*/", i + 2)
            end = n if end == -1 else end + 2
            chunk = script[i:end]
            line += chunk.count("\n")
            buffer.append(chunk)
            i = end
            continue
        if ch in ("'", '"'):
            j = i + 1
            while j < n:
                if script[j] == ch:
                    if j + 1 < n and script[j + 1] == ch:
                        j += 2
                        continue
                    break
                j += 1
            chunk = script[i:j + 1]
            line += chunk.count("\n")
            buffer.append(chunk)
            i = j + 1
            continue
        if ch.isalpha() or ch == "_":
            match = _WORD.match(script, i)
            assert match
            word = match.group(0)
            upper = word.upper()
            buffer.append(word)
            if len(head) < 4:
                head.append(upper)
                # CREATE [OR REPLACE] PROCEDURE / REPLACE PROCEDURE
                in_proc = head[0] in ("CREATE", "REPLACE") and "PROCEDURE" in head
            if in_proc:
                if upper in _OPENERS and last_word != "END":
                    block += 1
                elif upper == "END" and not _CONTROL_END.match(script, match.end()):
                    block = max(0, block - 1)
            last_word = upper
            i = match.end()
            continue
        if ch == "(":
            paren += 1
        elif ch == ")":
            paren = max(0, paren - 1)
        elif ch == ";" and paren == 0 and block == 0:
            buffer.append(ch)
            i += 1
            flush()
            continue
        buffer.append(ch)
        i += 1
    flush()
    return units


def _only_comments(text: str) -> bool:
    without = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    without = re.sub(r"--[^\n]*", "", without)
    return not without.strip(" \t\r\n;")
