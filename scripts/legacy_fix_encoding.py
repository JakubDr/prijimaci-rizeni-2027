import re
from pathlib import Path

root = Path.cwd()


def mojibake_score(text):
    markers = ("\u0139", "\u0102", "\u00e2", "\u00c4", "\u00c5", "\u00c3", "\u00c2", "\ufffd")
    return sum(text.count(marker) for marker in markers)


# Oprava kodovani HTML sablon.
for path in (root / "templates").glob("*.html"):
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = path.read_text(encoding="cp1250")

    try:
        candidate = text.encode("cp1250").decode("utf-8")
        if mojibake_score(candidate) < mojibake_score(text):
            text = candidate
            print("Opravena diakritika:", path.name)
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass

    if path.name == "register.html":
        text = re.sub(
            r'(<input\b[^>]*(?:id|name)="password"[^>]*>)',
            lambda m: re.sub(
                r'minlength="\d+"',
                'minlength="8"',
                m.group(1),
            ),
            text,
            flags=re.IGNORECASE,
        )

        for old in (10, 12):
            text = text.replace(
                f"Pou\u017eij alespo\u0148 {old} znak\u016f.",
                "Pou\u017eij alespo\u0148 8 znak\u016f.",
            )

    path.write_text(text, encoding="utf-8", newline="\n")

# Oprav serverovou validaci registrace.
main_path = root / "app" / "main.py"
main = main_path.read_text(encoding="utf-8")

main = re.sub(
    r"len\(password\)\s*<\s*(10|12)",
    "len(password) < 8",
    main,
)

# Explicitni UTF-8 charset pro HTML odpovedi.
needle = "    response = await call_next(request)\n"
addition = (
    '    if response.headers.get("content-type", "").lower().startswith("text/html"):\n'
    '        response.headers["content-type"] = "text/html; charset=utf-8"\n\n'
)

if "text/html; charset=utf-8" not in main:
    if needle not in main:
        raise SystemExit("Nelze najit HTTP middleware.")
    main = main.replace(needle, needle + addition, 1)

main_path.write_text(main, encoding="utf-8", newline="\n")

# Oprav administracni CLI.
cli_path = root / "app" / "cli.py"
cli = cli_path.read_text(encoding="utf-8")
cli = cli.replace(
    "not 12 <= len(password) <= 128",
    "not 8 <= len(password) <= 128",
)
cli = cli.replace("12 az 128 znaku", "8 az 128 znaku")
cli_path.write_text(cli, encoding="utf-8", newline="\n")

print("Kódování šablon a validace hesla upraveny.")
