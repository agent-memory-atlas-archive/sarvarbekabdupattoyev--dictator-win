"""Study 04 §23 cases 40-48: Markdown -> entities, UTF-16 offsets, splitting, rich markdown."""
from dictator.telegram.bot import fmt


def ents(f, kind=None):
    return [(e.type, f.text[_cp(f.text, e.offset):_cp(f.text, e.end)]) for e in f.entities
            if kind is None or e.type == kind]


def _cp(text, units):
    return fmt._cp_index(text, units)


def valid(f: fmt.Formatted) -> bool:
    total = fmt.u16(f.text)
    codes = [e for e in f.entities if e.is_code]
    for e in f.entities:
        if e.offset < 0 or e.length <= 0 or e.end > total:
            return False
        if e.is_emphasis and any(c.offset < e.end and e.offset < c.end for c in codes):
            return False
    return True


def test_emphasis_vector():
    f = fmt.render("**bold _inner_ end**~~gone~~***both*** a*b*c snake_case_name 2 * 3 * 4")
    assert f.text == "bold inner endgoneboth abc snake_case_name 2 * 3 * 4"
    assert [t for k, t in ents(f, "bold")] == ["bold inner end", "both"]
    assert [t for k, t in ents(f, "italic")] == ["inner", "both", "b"]
    assert [t for k, t in ents(f, "strikethrough")] == ["gone"]


def test_utf16_offsets_cyrillic_emoji_flags():
    f = fmt.render("Привет 👍🏽 🇺🇿 **жирный** `код`")
    bold = next(e for e in f.entities if e.type == "bold")
    code = next(e for e in f.entities if e.type == "code")
    prefix = "Привет 👍🏽 🇺🇿 "
    assert bold.offset == fmt.u16(prefix) and bold.length == 6
    assert code.offset == fmt.u16(prefix + "жирный ") and code.length == 3


def test_bold_split_around_code():
    f = fmt.render("**run `make` now**")
    assert f.text == "run make now"
    assert ents(f) == [("bold", "run "), ("code", "make"), ("bold", " now")]


def test_blocks_headings_lists_links_escapes():
    src = "# Title #\n- item\n* [ ] todo\n+ [x] done\n  3) third\n[docs](https://example.com/a_(b))\n[bad](javascript:alert(1))\n\\*not italic\\*\n---"
    f = fmt.render(src)
    lines = f.text.split("\n")
    assert lines[:5] == ["Title", "• item", "☐ todo", "☑ done", "  3. third"]
    assert ents(f, "bold") == [("bold", "Title")]
    link = next(e for e in f.entities if e.type == "text_link")
    assert link.url == "https://example.com/a_(b)" and lines[5] == "docs"
    assert lines[6] == "[bad](javascript:alert(1))"
    assert lines[7] == "*not italic*" and lines[8] == "———"


def test_fence_verbatim_with_language_and_unclosed():
    f = fmt.render("before\n```swift\nlet a = **b**\n```\nafter")
    pre = next(e for e in f.entities if e.type == "pre")
    assert pre.language == "swift" and f.text == "before\nlet a = **b**\nafter"
    assert ents(f, "pre") == [("pre", "let a = **b**")]
    assert not any(e.type == "bold" for e in f.entities)
    g = fmt.render("```py\nprint(1)")
    assert ents(g, "pre") == [("pre", "print(1)")]


def test_table_is_one_pre():
    f = fmt.render("| Name | Qty |\n|---|--:|\n| apple | 3 |\n| **kiwi** | 12 |")
    assert f.text == "Name  | Qty\n------+----\napple | 3\nkiwi  | 12"
    assert [e.type for e in f.entities] == ["pre"] and f.entities[0].language is None


def test_quotes():
    f = fmt.render("> **note** here\n> second")
    assert f.text == "note here\nsecond"
    assert ("blockquote", "note here\nsecond") in ents(f) and ("bold", "note") in ents(f)
    long = fmt.render("\n".join(f"> line {i}" for i in range(8)))
    assert long.entities[0].type == "expandable_blockquote"


def test_split_reopens_pre_and_bold():
    code = "\n".join(f"line {i} " + "x" * 30 for i in range(200))
    f = fmt.render("**" + "word " * 30 + "**\n```swift\n" + code + "\n```")
    parts = f.split(1000)
    assert len(parts) > 2
    for p in parts:
        assert valid(p) and fmt.u16(p.text) <= 1000
    assert all(any(e.type == "pre" and e.language == "swift" for e in p.entities) for p in parts[1:])
    bold = fmt.render("**" + ("bold " * 400).strip() + "**").split(1000)
    assert all(p.entities and p.entities[0].type == "bold" for p in bold)


def test_markdown_cut_closes_and_reopens_fence():
    src = "intro\n```python\n" + "\n".join(f"print({i})" for i in range(100)) + "\n```"
    head, rest = fmt.markdown_cut(src, 300)
    assert head.endswith("\n```") and rest.startswith("```python\n")
    assert fmt.render(head).entities[-1].type == "pre"
    assert fmt.render(rest).entities[0].language == "python"


def test_every_prefix_renders_valid_entities():
    src = ("# Plan\n\nSome **bold and `code` inside** and _it_ [link](https://a.example/x) ~~s~~\n"
           "- one\n- two with `x`\n> quote **b**\n```js\nlet x = 1\n```\n| a | b |\n|---|---|\n| 1 | 2 |\nend 👍🏽")
    for i in range(1, len(src) + 1):
        assert valid(fmt.render(src[:i])), src[:i]


def test_rich_markdown_neutralizes_outside_code():
    md = fmt.rich_markdown("<script>alert(1)</script> ![img](https://x.example/a.png)\n`<b>` keep\n```\n<raw>\n```")
    assert md.startswith("&lt;script>alert(1)&lt;/script> [img](https://x.example/a.png)")
    assert "`<b>` keep" in md and "\n<raw>\n" in md
    assert fmt.rich_markdown("x" * 35000) is None
    assert fmt.rich_markdown("a\n" * 401) is None


def test_wants_rich():
    assert fmt.wants_rich("| a | b |\n|---|---|\n| 1 | 2 |")
    assert not fmt.wants_rich("word " * 2000)  # long prose
    assert fmt.wants_rich("\n".join(f"- point number {i} " + "detail " * 10 for i in range(100)))
    assert not fmt.wants_rich("- short\n- list")


def test_thinking_display_has_no_doubled_ellipsis():
    msg = fmt.thinking_message(["a", "b", "c", "d"], "Thinking…")
    assert msg.text == "Thinking…\na\nb\nc\nd" and msg.entities[1].type == "expandable_blockquote"
    assert fmt.thinking_blocks([], "Thinking") == [{"type": "thinking", "text": "Thinking"}]
    assert fmt.thinking_blocks(["1", "2", "3", "4"], "Thinking")[0]["text"] == "2\n3\n4"
