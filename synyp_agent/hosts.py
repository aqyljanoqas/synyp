"""Сайттарды бұғаттау: Windows hosts файлына белгіленген блок қосу/алу."""
import re

BEGIN = "# synyp-begin (бұл жолдарды «Сынып» бағдарламасы басқарады)"
END = "# synyp-end"
DOMAIN = re.compile(r"^(?!-)[a-z0-9-]+(\.[a-z0-9-]+)+$")


def apply_block(text: str, domains: list[str], on: bool) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    out, skip = [], False
    for line in lines:
        if line.strip() == BEGIN:
            skip = True
            continue
        if line.strip() == END:
            skip = False
            continue
        if not skip:
            out.append(line)
    base = "\n".join(out).rstrip("\n") + "\n"
    if not on:
        return base
    names = []
    for d in domains:
        d = d.strip().lower()
        if not DOMAIN.match(d):
            continue
        for n in (d, d[4:] if d.startswith("www.") else "www." + d):
            if n not in names:
                names.append(n)
    if not names:
        return base
    block = [BEGIN] + [f"0.0.0.0 {n}\n:: {n}".rstrip() for n in names] + [END]
    return base + "\n".join(block) + "\n"
