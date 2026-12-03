"""Render a college-teaching storyboard as a polished, editable PowerPoint."""

import re
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Inches, Pt

_HEADING = re.compile(r"^(#{1,3})\s+(.+)$")
_LIST = re.compile(r"^(?:[-*•]|\d+[.)])\s+")
_TIME_SUFFIX = re.compile(r"\s+(?:\[\d+\s*(?:min|minutes)?\]|\(\d+\s*(?:min|minutes)\))$", re.I)
_INTERNAL_BRANDING = re.compile(r"\b(?:open\s*manus|manus)\b", re.I)
_MAX_BULLETS_PER_SLIDE = 4
_MAX_CHARS_PER_BULLET = 180
_MAX_IMAGES = 6

_NAVY = RGBColor(25, 39, 68)
_INK = RGBColor(33, 45, 64)
_SLATE = RGBColor(79, 94, 114)
_TEAL = RGBColor(0, 112, 118)
_GOLD = RGBColor(238, 177, 69)
_PAPER = RGBColor(247, 249, 252)
_WHITE = RGBColor(255, 255, 255)
_PALE_BLUE = RGBColor(231, 239, 248)
_PALE_TEAL = RGBColor(225, 243, 241)
_PALE_GOLD = RGBColor(251, 242, 222)
_PALE_PURPLE = RGBColor(239, 235, 248)
_CARD_COLORS = (_PALE_BLUE, _PALE_TEAL, _PALE_GOLD, _PALE_PURPLE)

_W = Inches(13.333)
_H = Inches(7.5)


def _clean(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text)
    text = re.sub(r"`+", "", text)
    text = re.sub(r"(?<!\w)(\*\*|__|\*|_)(.+?)\1(?!\w)", r"\2", text)
    return text.strip()


def _split_long_text(text: str) -> list[str]:
    words = text.split()
    parts = []
    current = []
    length = 0
    for word in words:
        if current and length + len(word) + 1 > _MAX_CHARS_PER_BULLET:
            parts.append(" ".join(current))
            current = []
            length = 0
        current.append(word)
        length += len(word) + 1
    if current:
        parts.append(" ".join(current))
    return parts


def _parse_storyboard(markdown: str) -> tuple[str, str, dict[str, str], list[dict]]:
    title = "College Teaching Deck"
    subtitle = ""
    metadata: dict[str, str] = {}
    sections: list[dict] = []
    current: dict | None = None
    paragraph: list[str] = []
    in_code = False

    def flush_paragraph():
        nonlocal subtitle
        if not paragraph:
            return
        text = _clean(" ".join(line.strip() for line in paragraph))
        paragraph.clear()
        if not text:
            return
        if current is None:
            if not subtitle:
                subtitle = text
            return
        current["bullets"].extend(_split_long_text(text))

    for raw_line in markdown.splitlines():
        line = raw_line.strip()
        if line.startswith("```"):
            in_code = not in_code
            flush_paragraph()
            continue
        if in_code:
            continue

        heading = _HEADING.match(line)
        if heading:
            flush_paragraph()
            level = len(heading.group(1))
            heading_text = _clean(heading.group(2))
            if level == 1 and title == "College Teaching Deck":
                title = heading_text
                continue
            if level == 2:
                current = {
                    "title": _TIME_SUFFIX.sub("", heading_text).strip(),
                    "time": _TIME_SUFFIX.search(heading_text).group(0).strip(" []()")
                    if _TIME_SUFFIX.search(heading_text)
                    else "",
                    "bullets": [],
                    "visuals": [],
                    "notes": [],
                }
                sections.append(current)
                continue
            if level == 3:
                if current is not None:
                    current["bullets"].append(_clean(heading_text))
                continue

        if not current:
            for label in ("Subtitle", "Audience", "Duration"):
                match = re.match(rf"^{label}\s*:\s*(.*)$", line, re.I)
                if match:
                    metadata[label.lower()] = _clean(match.group(1))
                    break

        if not line:
            flush_paragraph()
            continue
        if _LIST.match(line):
            flush_paragraph()
            text = _clean(_LIST.sub("", line))
            if current is not None and text.lower().startswith(
                ("instructor notes:", "teacher notes:", "answer key:")
            ):
                current["notes"].append(text.split(":", 1)[1].strip())
            elif current is not None and text.lower().startswith("visual:"):
                current["visuals"].extend(_split_long_text(text.split(":", 1)[1].strip()))
            elif current is not None:
                current["bullets"].extend(_split_long_text(text))
            continue
        if current is not None and line.lower().startswith(
            ("instructor notes:", "teacher notes:", "answer key:")
        ):
            flush_paragraph()
            current["notes"].append(line.split(":", 1)[1].strip())
            continue
        if current is not None and line.lower().startswith("visual:"):
            flush_paragraph()
            current["visuals"].extend(_split_long_text(line.split(":", 1)[1].strip()))
            continue
        if current is None and line.lower().startswith("subtitle:"):
            metadata["subtitle"] = _clean(line.split(":", 1)[1])
            continue
        if current is None and re.match(r"^(audience|duration)\s*:", line, re.I):
            label, value = line.split(":", 1)
            metadata[label.lower()] = _clean(value)
            continue
        paragraph.append(line)
    flush_paragraph()
    subtitle = metadata.get("subtitle", subtitle)

    for section in sections:
        section["bullets"] = [bullet for bullet in section["bullets"] if bullet]
    sections = [section for section in sections if section["bullets"] or section["visuals"]]
    if not sections:
        sections = [{
            "title": "Teaching overview",
            "time": "",
            "bullets": _split_long_text(_clean(markdown)) or ["No presentation content was generated."],
            "visuals": [],
        }]
    return title, subtitle, metadata, sections


def _set_background(slide, color: RGBColor = _PAPER):
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def _add_rect(slide, x, y, width, height, color, rounded=True):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(shape_type, x, y, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    shape.line.fill.background()
    if rounded:
        shape.adjustments[0] = 0.12
    return shape


def _add_text(
    slide,
    text: str,
    x,
    y,
    width,
    height,
    *,
    size=18,
    color=_INK,
    bold=False,
    font="Aptos",
    align=PP_ALIGN.LEFT,
    valign=MSO_ANCHOR.MIDDLE,
    margin=0,
):
    box = slide.shapes.add_textbox(x, y, width, height)
    frame = box.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    frame.margin_left = Inches(margin)
    frame.margin_right = Inches(margin)
    frame.margin_top = Inches(margin)
    frame.margin_bottom = Inches(margin)
    frame.vertical_anchor = valign
    paragraph = frame.paragraphs[0]
    paragraph.alignment = align
    run = paragraph.add_run()
    run.text = text
    run.font.name = font
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    return box


def _add_footer(slide, slide_number: int, total: int, *, dark=False):
    color = RGBColor(191, 204, 219) if dark else _SLATE
    _add_text(
        slide,
        "GENREP  /  COLLEGE TEACHING",
        Inches(0.58),
        Inches(7.12),
        Inches(4.5),
        Inches(0.2),
        size=8,
        color=color,
        bold=True,
    )
    _add_text(
        slide,
        f"{slide_number:02d}  /  {total:02d}",
        Inches(11.45),
        Inches(7.12),
        Inches(1.25),
        Inches(0.2),
        size=8,
        color=color,
        align=PP_ALIGN.RIGHT,
    )


def _add_cover(presentation, title: str, subtitle: str, metadata: dict, total: int):
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    _set_background(slide, _NAVY)
    _add_rect(slide, Inches(0), Inches(0), Inches(0.22), _H, _TEAL, rounded=False)
    _add_rect(slide, Inches(9.45), Inches(0.12), Inches(3.78), Inches(2.75), RGBColor(32, 57, 91))
    _add_rect(slide, Inches(10.3), Inches(4.92), Inches(2.9), Inches(2.45), RGBColor(32, 57, 91))
    _add_rect(slide, Inches(10.35), Inches(1.3), Inches(1.05), Inches(1.05), _GOLD)
    _add_text(
        slide,
        "FACULTY TEACHING DECK",
        Inches(0.95),
        Inches(1.15),
        Inches(5.5),
        Inches(0.35),
        size=11,
        color=RGBColor(117, 220, 216),
        bold=True,
    )
    _add_text(
        slide,
        title,
        Inches(0.95),
        Inches(1.8),
        Inches(9.9),
        Inches(1.7),
        size=34,
        color=_WHITE,
        bold=True,
        valign=MSO_ANCHOR.BOTTOM,
    )
    if subtitle:
        _add_text(
            slide,
            subtitle,
            Inches(0.98),
            Inches(3.75),
            Inches(8.7),
            Inches(0.9),
            size=19,
            color=RGBColor(217, 226, 238),
            valign=MSO_ANCHOR.TOP,
        )
    details = "  •  ".join(
        value for value in (metadata.get("audience", ""), metadata.get("duration", "")) if value
    )
    if details:
        _add_text(
            slide,
            details,
            Inches(0.98),
            Inches(5.55),
            Inches(8.5),
            Inches(0.45),
            size=12,
            color=RGBColor(191, 204, 219),
        )
    _add_footer(slide, 1, total, dark=True)
    return slide


def _render_content_slide(presentation, section: dict, page: int, total: int):
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    _set_background(slide)
    _add_rect(slide, Inches(0), Inches(0), _W, Inches(0.12), _TEAL, rounded=False)

    section_title = section["title"]
    title_size = 27 if len(section_title) < 47 else 23
    _add_text(
        slide,
        section_title,
        Inches(0.62),
        Inches(0.42),
        Inches(10.2),
        Inches(0.7),
        size=title_size,
        color=_NAVY,
        bold=True,
    )
    if section.get("time"):
        _add_rect(slide, Inches(11.15), Inches(0.56), Inches(1.55), Inches(0.42), _PALE_TEAL)
        _add_text(
            slide,
            section["time"].upper(),
            Inches(11.2),
            Inches(0.59),
            Inches(1.45),
            Inches(0.25),
            size=9,
            color=_TEAL,
            bold=True,
            align=PP_ALIGN.CENTER,
        )
    _add_rect(slide, Inches(0.62), Inches(1.22), Inches(0.72), Inches(0.055), _GOLD, rounded=False)

    bullets = section["bullets"]
    visuals = section.get("visuals", [])
    card_top = Inches(1.62)
    visual_height = Inches(0.9) if visuals else Inches(0)
    available_height = Inches(4.9) - visual_height
    columns = 2 if len(bullets) > 1 else 1
    rows = (len(bullets) + columns - 1) // columns
    gutter_x = Inches(0.22)
    gutter_y = Inches(0.2)
    left = Inches(0.62)
    full_width = Inches(12.05)
    card_width = (full_width - gutter_x * (columns - 1)) / columns
    card_height = min(Inches(1.55), (available_height - gutter_y * (rows - 1)) / max(rows, 1))

    for index, bullet in enumerate(bullets):
        row, column = divmod(index, columns)
        x = left + column * (card_width + gutter_x)
        y = card_top + row * (card_height + gutter_y)
        featured = index == 0
        card_color = _NAVY if featured else _CARD_COLORS[index % len(_CARD_COLORS)]
        number_color = _GOLD if featured else (_TEAL if index % 2 else _NAVY)
        text_color = _WHITE if featured else _INK
        _add_rect(slide, x, y, card_width, card_height, card_color)
        _add_text(
            slide,
            f"{index + 1:02d}",
            x + Inches(0.18),
            y + Inches(0.14),
            Inches(0.46),
            Inches(0.36),
            size=11,
            color=number_color,
            bold=True,
        )
        _add_text(
            slide,
            bullet,
            x + Inches(0.72),
            y + Inches(0.14),
            card_width - Inches(0.94),
            card_height - Inches(0.28),
            size=17 if len(bullet) < 120 else 15 if len(bullet) < 160 else 13,
            color=text_color,
            valign=MSO_ANCHOR.MIDDLE,
        )

    if visuals:
        visual_text = "  ".join(visuals[:2])
        _add_rect(slide, Inches(0.62), Inches(6.1), Inches(12.05), Inches(0.62), _NAVY)
        _add_text(
            slide,
            "VISUAL",
            Inches(0.82),
            Inches(6.24),
            Inches(1.1),
            Inches(0.25),
            size=9,
            color=RGBColor(117, 220, 216),
            bold=True,
        )
        _add_text(
            slide,
            visual_text,
            Inches(2.0),
            Inches(6.18),
            Inches(10.35),
            Inches(0.37),
            size=11,
            color=_WHITE,
        )

    _add_footer(slide, page, total)
    if section.get("notes"):
        slide.notes_slide.notes_text_frame.text = "\n\n".join(section["notes"])
    return slide


def _add_image_slides(presentation, images: list[str], start_page: int, total: int):
    from PIL import Image as PILImage

    valid_images = []
    for image_path in images:
        path = Path(image_path)
        if path.suffix.lower() not in {".png", ".jpg", ".jpeg"} or not path.is_file():
            continue
        try:
            with PILImage.open(path) as image:
                image.verify()
        except (OSError, ValueError) as exc:
            raise ValueError(f"Could not embed generated visual {path.name}: {exc}") from exc
        valid_images.append(path)

    for index, path in enumerate(valid_images[:_MAX_IMAGES]):
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        _set_background(slide)
        _add_rect(slide, Inches(0), Inches(0), _W, Inches(0.12), _TEAL, rounded=False)
        _add_text(
            slide,
            "RESEARCH VISUAL",
            Inches(0.62),
            Inches(0.38),
            Inches(4.0),
            Inches(0.25),
            size=9,
            color=_TEAL,
            bold=True,
        )
        _add_text(
            slide,
            path.stem.replace("_", " ").replace("-", " ").title(),
            Inches(0.62),
            Inches(0.78),
            Inches(11.5),
            Inches(0.62),
            size=25,
            color=_NAVY,
            bold=True,
        )
        with PILImage.open(path) as image:
            width, height = image.size
        max_width, max_height = Inches(11.5), Inches(5.15)
        ratio = min(max_width / width, max_height / height)
        image_width, image_height = int(width * ratio), int(height * ratio)
        x = int((_W - image_width) / 2)
        y = Inches(1.62) + int((max_height - image_height) / 2)
        slide.shapes.add_picture(str(path), x, y, width=image_width, height=image_height)
        _add_footer(slide, start_page + index, total)


def generate_presentation(
    markdown: str, output_path: Path, images: list[str] | None = None
) -> Path:
    """Create an accessible, source-aware, editable college-teaching deck."""
    if _INTERNAL_BRANDING.search(markdown) or any(
        _INTERNAL_BRANDING.search(Path(path).stem) for path in images or []
    ):
        raise ValueError(
            "The generated deck contains internal platform branding; regenerate it without that content."
        )
    title, subtitle, metadata, sections = _parse_storyboard(markdown)
    content_sections = [
        section for section in sections if "reference" not in section["title"].lower()
    ]
    reference_sections = [
        section for section in sections if "reference" in section["title"].lower()
    ]
    image_paths = images or []
    usable_images = [
        path for path in image_paths
        if Path(path).suffix.lower() in {".png", ".jpg", ".jpeg"} and Path(path).is_file()
    ][:_MAX_IMAGES]
    total_slides = 1 + sum(
        max(1, (len(section["bullets"]) + _MAX_BULLETS_PER_SLIDE - 1) // _MAX_BULLETS_PER_SLIDE)
        for section in (*content_sections, *reference_sections)
    ) + len(usable_images)

    presentation = Presentation()
    presentation.slide_width = _W
    presentation.slide_height = _H
    presentation.core_properties.title = title
    presentation.core_properties.subject = "College teaching presentation"
    presentation.core_properties.author = "GenRep"

    _add_cover(presentation, title, subtitle, metadata, total_slides)
    page_number = 2
    for section in content_sections:
        bullets = section["bullets"] or [""]
        for offset in range(0, len(bullets), _MAX_BULLETS_PER_SLIDE):
            page_section = {
                **section,
                "bullets": bullets[offset : offset + _MAX_BULLETS_PER_SLIDE],
            }
            _render_content_slide(presentation, page_section, page_number, total_slides)
            page_number += 1

    _add_image_slides(presentation, usable_images, page_number, total_slides)
    page_number += len(usable_images)
    for section in reference_sections:
        bullets = section["bullets"] or [""]
        for offset in range(0, len(bullets), _MAX_BULLETS_PER_SLIDE):
            page_section = {
                **section,
                "bullets": bullets[offset : offset + _MAX_BULLETS_PER_SLIDE],
            }
            _render_content_slide(presentation, page_section, page_number, total_slides)
            page_number += 1

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    presentation.save(output_path)
    return output_path
