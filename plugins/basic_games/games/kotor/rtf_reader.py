"""Read text from TSLPatcher RTF documents."""
import re


def rtf_to_text(rtf: str) -> str:
    out: list[str] = []
    stack: list[tuple[bool, bool]] = []
    ignorable = False
    uc_skip = 1
    skip = 0
    i = 0
    length = len(rtf)
    destinations = {
        "fonttbl",
        "colortbl",
        "stylesheet",
        "info",
        "pict",
        "object",
        "header",
        "footer",
        "headerl",
        "headerr",
        "footerl",
        "footerr",
        "ftnsep",
        "ftnsepc",
        "ftncn",
        "annotation",
        "xmlopen",
        "xmlattrname",
        "xmlattrvalue",
        "xmlclose",
        "fldinst",
        "fldrslt",
    }

    while i < length:
        ch = rtf[i]
        if skip:
            skip -= 1
        elif ch == "{":
            stack.append((ignorable, False))
        elif ch == "}":
            if stack:
                ignorable, _ = stack.pop()
        elif ch == "\\":
            i += 1
            if i >= length:
                break
            ch = rtf[i]
            if ch in "\\{}":
                if not ignorable:
                    out.append(ch)
            elif ch == "*":
                ignorable = True
            elif ch == "'":
                if i + 2 < length and not ignorable:
                    try:
                        out.append(bytes.fromhex(rtf[i + 1 : i + 3]).decode("cp1252", errors="ignore"))
                    except ValueError:
                        pass
                i += 2
            else:
                start = i
                while i < length and rtf[i].isalpha():
                    i += 1
                word = rtf[start:i]
                sign = 1
                if i < length and rtf[i] == "-":
                    sign = -1
                    i += 1
                num_start = i
                while i < length and rtf[i].isdigit():
                    i += 1
                num = sign * int(rtf[num_start:i]) if i > num_start else None
                if i < length and rtf[i] == " ":
                    pass
                else:
                    i -= 1

                if word in destinations:
                    ignorable = True
                if word == "par" or word == "line":
                    if not ignorable:
                        out.append("\n")
                elif word == "tab":
                    if not ignorable:
                        out.append("\t")
                elif word == "uc" and num is not None:
                    uc_skip = num
                elif word == "u":
                    if not ignorable and num is not None:
                        if num < 0:
                            num += 65536
                        out.append(chr(num))
                    skip = uc_skip
        elif ch in "\r\n":
            pass
        elif not ignorable:
            out.append(ch)
        i += 1

    text = "".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
