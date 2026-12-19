import json
import os
import re
import subprocess
from datetime import datetime
from fpdf import FPDF, XPos, YPos


SUBJECT_THEMES = {
    "pharmacology": {
        "primary": (15, 95, 110),      # Deep Teal
        "light": (230, 245, 243),
        "accent": (20, 130, 120),
        "watermark": (232, 242, 244),
    },
    "pharmaceutics": {
        "primary": (48, 63, 159),      # Indigo
        "light": (232, 234, 246),
        "accent": (63, 81, 181),
        "watermark": (236, 238, 248),
    },
    "pharmaceutical chemistry": {
        "primary": (140, 28, 55),      # Burgundy / Crimson
        "light": (250, 235, 238),
        "accent": (175, 40, 70),
        "watermark": (248, 236, 239),
    },
    "pharmacognosy": {
        "primary": (27, 94, 32),       # Forest Green
        "light": (232, 245, 233),
        "accent": (46, 125, 50),
        "watermark": (234, 244, 235),
    },
    "jurisprudence": {
        "primary": (55, 71, 79),       # Slate
        "light": (236, 239, 241),
        "accent": (180, 120, 20),      # Gold accent
        "watermark": (238, 240, 242),
    },
    "biochemistry": {
        "primary": (106, 27, 154),     # Deep Purple
        "light": (243, 229, 245),
        "accent": (142, 36, 170),
        "watermark": (243, 234, 246),
    },
    "microbiology": {
        "primary": (0, 105, 148),      # Ocean Blue
        "light": (225, 245, 254),
        "accent": (2, 136, 209),
        "watermark": (232, 244, 250),
    },
    "anatomy": {
        "primary": (26, 35, 126),      # Navy
        "light": (232, 234, 246),
        "accent": (40, 53, 147),
        "watermark": (235, 237, 247),
    },
}

DEFAULT_THEME = SUBJECT_THEMES["pharmacology"]


def get_theme(subject: str) -> dict:
    key = subject.strip().lower()
    for name, theme in SUBJECT_THEMES.items():
        if name in key:
            return theme
    return DEFAULT_THEME


def _safe_int(val, default: int) -> int:
    m = re.search(r"\d+", str(val)) if val is not None else None
    return int(m.group()) if m else default


def clean_text(text: str) -> str:
    """Strip markup tags and transliterate symbols for built-in PDF fonts only."""
    text = str(text)
    text = re.sub(r"\[/?(?:b|i|u|s|color[^\]]*)\]", "", text)
    replacements = {
        "\u2018": "'", "\u2019": "'",
        "\u201c": '"', "\u201d": '"',
        "\u2013": "-", "\u2014": "-",
        "\u2022": "-", "\u00a0": " ",
        "\u03b1": "alpha", "\u03b2": "beta", "\u03b3": "gamma",
        "\u03b4": "delta", "\u03bc": "u", "\u0394": "Delta",
        "\u0391": "Alpha", "\u0392": "Beta",
        "\u2192": "->", "\u2190": "<-", "\u2194": "<->",
        "\u2191": "(up)", "\u2193": "(down)",
        "\u2265": ">=", "\u2264": "<=", "\u2260": "!=",
        "\u2248": "~", "\u00b1": "+/-", "\u00d7": "x",
        "\u00bd": "1/2", "\u00bc": "1/4", "\u00be": "3/4",
        "\u2080": "0", "\u2081": "1", "\u2082": "2", "\u2083": "3", "\u2084": "4",
        "\u2085": "5", "\u2086": "6", "\u2087": "7", "\u2088": "8", "\u2089": "9",
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
    return text.encode("latin-1", "ignore").decode("latin-1")


class PharmaNotePDF(FPDF):
    def __init__(self, subject: str, topic: str, author: str = "Prabhjot Singh"):
        super().__init__()
        self.subject = clean_text(subject)
        self.topic = clean_text(topic)
        self.author = clean_text(author)
        self.theme = get_theme(subject)
        self.set_auto_page_break(auto=True, margin=18)

    def draw_cover_page(self):
        self.add_page()
        p_r, p_g, p_b = self.theme["primary"]
        l_r, l_g, l_b = self.theme["light"]
        a_r, a_g, a_b = self.theme["accent"]

        # Outer border & top accent band
        self.set_draw_color(p_r, p_g, p_b)
        self.set_line_width(0.8)
        self.rect(10, 10, 190, 277)

        self.set_fill_color(p_r, p_g, p_b)
        self.rect(10, 10, 190, 48, style="F")

        # Brand header on cover
        self.set_xy(18, 22)
        self.set_font("Helvetica", "B", 11)
        self.set_text_color(210, 235, 235)
        self.cell(0, 6, "PHARMACY QUIZZZ  |  HIGH-YIELD STUDY NOTES", align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        self.set_xy(18, 34)
        self.set_font("Helvetica", "B", 20)
        self.set_text_color(255, 255, 255)
        self.cell(0, 10, self.subject.upper(), align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        # Subject-based subtle watermark in center of cover
        w_r, w_g, w_b = self.theme["watermark"]
        self.set_font("Helvetica", "B", 34)
        self.set_text_color(w_r, w_g, w_b)
        with self.rotation(35, x=105, y=155):
            self.set_xy(15, 145)
            self.cell(180, 16, self.subject.upper(), align="C")

        # Topic Title block
        self.set_xy(20, 95)
        self.set_font("Helvetica", "B", 11)
        self.set_text_color(a_r, a_g, a_b)
        self.cell(170, 8, "TOPIC", align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        self.set_x(20)
        self.set_font("Helvetica", "B", 24)
        self.set_text_color(25, 25, 25)
        self.multi_cell(170, 12, self.topic, align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        # Divider line
        self.ln(8)
        self.set_draw_color(a_r, a_g, a_b)
        self.set_line_width(0.7)
        self.line(75, self.get_y(), 135, self.get_y())
        self.ln(12)

        # Author credit
        self.set_x(20)
        self.set_font("Helvetica", "", 12)
        self.set_text_color(90, 90, 90)
        self.cell(170, 7, "Prepared by", align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        self.set_x(20)
        self.set_font("Helvetica", "B", 16)
        self.set_text_color(p_r, p_g, p_b)
        self.cell(170, 9, self.author, align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        # Bottom CTA Box (App + Telegram Channel)
        box_y = 225
        self.set_fill_color(l_r, l_g, l_b)
        self.set_draw_color(p_r, p_g, p_b)
        self.set_line_width(0.6)
        self.rect(20, box_y, 170, 44, style="DF")

        self.set_xy(24, box_y + 6)
        self.set_font("Helvetica", "B", 12)
        self.set_text_color(p_r, p_g, p_b)
        self.cell(162, 7, "PRACTICE MCQs & DAILY QUIZZES", align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        self.set_x(24)
        self.set_font("Helvetica", "", 10.5)
        self.set_text_color(45, 45, 45)
        self.cell(162, 7, "Download our app: RxBank: Pharma Quiz", align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        self.set_x(24)
        self.set_font("Helvetica", "B", 11)
        self.set_text_color(a_r, a_g, a_b)
        self.cell(
            162, 8,
            "Join our Telegram Channel: t.me/pharmacyquizzz",
            align="C",
            link="https://t.me/pharmacyquizzz",
            new_x=XPos.LMARGIN,
            new_y=YPos.NEXT,
        )

    def header(self):
        if self.page_no() == 1:
            return  # Cover page has its own layout

        p_r, p_g, p_b = self.theme["primary"]
        w_r, w_g, w_b = self.theme["watermark"]

        # Dual diagonal watermark: Brand + Subject
        self.set_text_color(w_r, w_g, w_b)
        with self.rotation(40, x=105, y=155):
            self.set_font("Helvetica", "B", 34)
            self.set_xy(20, 138)
            self.cell(170, 14, "PHARMACY QUIZZZ", align="C")
            self.set_font("Helvetica", "B", 22)
            self.set_xy(20, 156)
            self.cell(170, 12, self.subject.upper(), align="C")

        # Page border
        self.set_draw_color(p_r, p_g, p_b)
        self.set_line_width(0.4)
        self.rect(8, 8, 194, 281)

        # Compact running header
        self.set_fill_color(p_r, p_g, p_b)
        self.rect(8, 8, 194, 12, style="F")
        self.set_xy(14, 10)
        self.set_font("Helvetica", "B", 9.5)
        self.set_text_color(255, 255, 255)
        self.cell(0, 8, f"{self.subject.upper()}  |  {self.topic}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(6)

    def footer(self):
        if self.page_no() == 1:
            return

        p_r, p_g, p_b = self.theme["primary"]
        self.set_y(-16)
        self.set_draw_color(200, 215, 215)
        self.line(14, self.get_y(), 196, self.get_y())
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(p_r, p_g, p_b)
        self.cell(95, 8, "Telegram: t.me/pharmacyquizzz", align="L", link="https://t.me/pharmacyquizzz")
        self.set_font("Helvetica", "", 9)
        self.set_text_color(110, 110, 110)
        self.cell(0, 8, f"Page {self.page_no() - 1}", align="R")


CALLOUT_STYLES = {
    "warning": {
        "fill": (255, 240, 238),
        "border": (190, 50, 45),
        "title": (155, 30, 25),
        "body": (110, 25, 20),
    },
    "pearl": {
        "fill": (232, 248, 236),
        "border": (34, 139, 87),
        "title": (20, 105, 60),
        "body": (20, 90, 50),
    },
    "mnemonic": {
        "fill": (238, 238, 252),
        "border": (75, 70, 170),
        "title": (55, 50, 140),
        "body": (40, 35, 110),
    },
}


def build_note_files(note_data: dict, out_dir: str = "generated_notes") -> tuple[str, str]:
    """Generate both a themed PDF (with cover page) and a schema_version=1 JSON file."""
    os.makedirs(out_dir, exist_ok=True)
    subject = note_data.get("subject", "Pharmacy")
    topic = note_data.get("topic", "Study Notes")
    author = note_data.get("author", "Prabhjot Singh")

    slug = re.sub(r"[^a-zA-Z0-9]+", "_", f"{subject}_{topic}").strip("_")
    stamp = datetime.now().strftime("%Y%m%d")
    base_name = f"{slug}_{stamp}"

    pdf_path = os.path.join(out_dir, f"{base_name}.pdf")
    json_path = os.path.join(out_dir, f"{base_name}.json")

    if "blocks" in note_data:
        json_payload = {
            "schema_version": _safe_int(note_data.get("schema_version"), 1),
            "subject": str(subject),
            "unit": str(note_data.get("unit", "General")),
            "topic": str(topic),
            "read_time_min": _safe_int(note_data.get("read_time_min"), 3),
            "blocks": note_data.get("blocks", []),
        }
    else:
        json_payload = note_data

    # Preserve raw Unicode & [b]...[/b] tags in the saved JSON
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(json_payload, f, indent=2, ensure_ascii=False)

    pdf = PharmaNotePDF(subject, topic, author=author)
    pdf.set_left_margin(14)
    pdf.set_right_margin(14)

    # Page 1: Cover Page (unchanged theme)
    pdf.draw_cover_page()

    # Page 2+: Notes Content
    pdf.add_page()
    p_r, p_g, p_b = pdf.theme["primary"]
    l_r, l_g, l_b = pdf.theme["light"]

    def _draw_heading(title: str):
        pdf.set_x(pdf.l_margin)
        pdf.set_fill_color(l_r, l_g, l_b)
        pdf.set_text_color(p_r, p_g, p_b)
        pdf.set_font("Helvetica", "B", 12)
        pdf.cell(pdf.epw, 8, f"  {clean_text(title)}", fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(2)

    if "blocks" in note_data:
        for block in note_data.get("blocks", []):
            btype = str(block.get("type", "")).lower()

            if btype == "summary":
                text = clean_text(block.get("text", ""))
                if text:
                    pdf.set_x(pdf.l_margin)
                    pdf.set_fill_color(l_r, l_g, l_b)
                    pdf.set_draw_color(p_r, p_g, p_b)
                    pdf.set_text_color(30, 30, 30)
                    pdf.set_font("Helvetica", "I", 10.5)
                    pdf.multi_cell(pdf.epw, 6, f"  {text}", border=1, fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                    pdf.ln(4)

            elif btype == "bullets":
                if block.get("title"):
                    _draw_heading(block["title"])
                pdf.set_text_color(35, 35, 35)
                pdf.set_font("Helvetica", "", 11)
                for item in block.get("items", []):
                    pdf.set_x(18)
                    pdf.multi_cell(pdf.epw - 4, 6, f"- {clean_text(item)}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                    pdf.ln(1)
                pdf.ln(3)

            elif btype == "steps":
                if block.get("title"):
                    _draw_heading(block["title"])
                pdf.set_text_color(35, 35, 35)
                pdf.set_font("Helvetica", "", 11)
                for idx, item in enumerate(block.get("items", []), 1):
                    pdf.set_x(18)
                    pdf.multi_cell(pdf.epw - 4, 6, f"{idx}. {clean_text(item)}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                    pdf.ln(1)
                pdf.ln(3)

            elif btype == "table":
                if block.get("title"):
                    _draw_heading(block["title"])
                headers = [clean_text(h) for h in block.get("headers", [])]
                rows = block.get("rows", [])
                if headers:
                    pdf.set_x(pdf.l_margin)
                    pdf.set_font("Helvetica", "", 9.5)
                    pdf.set_text_color(35, 35, 35)
                    pdf.set_draw_color(p_r, p_g, p_b)
                    with pdf.table(line_height=5.5, text_align="LEFT", width=pdf.epw) as table:
                        hdr = table.row()
                        for h in headers:
                            hdr.cell(h)
                        for r_data in rows:
                            row = table.row()
                            for i in range(len(headers)):
                                val = r_data[i] if i < len(r_data) else ""
                                row.cell(clean_text(val))
                    pdf.set_x(pdf.l_margin)
                    pdf.ln(4)

            elif btype == "callout":
                style_key = str(block.get("style", "pearl")).lower()
                st = CALLOUT_STYLES.get(style_key, CALLOUT_STYLES["pearl"])
                title = clean_text(block.get("title", style_key.upper()))
                items = block.get("items") or ([block["text"]] if block.get("text") else [])

                pdf.set_x(pdf.l_margin)
                pdf.set_fill_color(*st["fill"])
                pdf.set_draw_color(*st["border"])
                pdf.set_text_color(*st["title"])
                pdf.set_font("Helvetica", "B", 11.5)
                pdf.cell(pdf.epw, 8, f"  {title}", border=1, fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

                pdf.set_font("Helvetica", "", 10.5)
                pdf.set_text_color(*st["body"])
                for item in items:
                    pdf.set_x(pdf.l_margin)
                    pdf.multi_cell(pdf.epw, 6, f"  * {clean_text(item)}", border="LR", fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                pdf.set_x(pdf.l_margin)
                pdf.cell(pdf.epw, 1, "", border="T", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                pdf.ln(3)
    else:
        # Fallback for legacy sections/exam_pearls format
        for section in note_data.get("sections", []):
            _draw_heading(section.get("heading", ""))
            pdf.set_text_color(35, 35, 35)
            pdf.set_font("Helvetica", "", 11)
            for pt in section.get("points", []):
                pdf.set_x(18)
                pdf.multi_cell(pdf.epw - 4, 6, f"- {clean_text(pt)}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                pdf.ln(1)
            pdf.ln(3)

        pearls = note_data.get("exam_pearls", [])
        if pearls:
            st = CALLOUT_STYLES["pearl"]
            pdf.set_fill_color(*st["fill"])
            pdf.set_draw_color(*st["border"])
            pdf.set_text_color(*st["title"])
            pdf.set_font("Helvetica", "B", 12)
            pdf.cell(pdf.epw, 8, "  HIGH-YIELD EXAM PEARLS", border=1, fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.set_font("Helvetica", "", 10.5)
            pdf.set_text_color(*st["body"])
            for pearl in pearls:
                pdf.set_x(pdf.l_margin)
                pdf.multi_cell(pdf.epw, 6, f"  * {clean_text(pearl)}", border="LR", fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.cell(pdf.epw, 1, "", border="T", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf.output(pdf_path)
    return pdf_path, json_path


def upload_to_gdrive(file_path: str, remote_folder: str = "gdrive:Pharmacy_Notes") -> bool:
    """Upload a file to Google Drive via rclone."""
    result = subprocess.run(
        ["rclone", "copy", file_path, remote_folder],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print("rclone error:", result.stderr)
        return False
    return True


if __name__ == "__main__":
    sample_note = {
        "subject": "Pharmacology",
        "topic": "Beta Blockers (Quick Revision)",
        "author": "Prabhjot Singh",
        "sections": [
            {
                "heading": "1. Classification",
                "points": [
                    "Non-selective (Beta-1 & Beta-2): Propranolol, Timolol, Nadolol.",
                    "Cardioselective (Beta-1): Atenolol, Metoprolol, Bisoprolol, Esmolol.",
                    "With Alpha-1 blocking action: Labetalol, Carvedilol."
                ]
            },
            {
                "heading": "2. Key Clinical Uses",
                "points": [
                    "Hypertension, angina pectoris, and post-MI cardioprotection.",
                    "Propranolol: Migraine prophylaxis, essential tremor, thyroid storm.",
                    "Timolol eye drops: Open-angle glaucoma (reduces aqueous humor)."
                ]
            }
        ],
        "exam_pearls": [
            "Esmolol is the shortest-acting beta blocker (metabolized by RBC esterases).",
            "Avoid non-selective beta blockers in asthma and COPD due to bronchospasm."
        ]
    }

    pdf_file, json_file = build_note_files(sample_note)
    print("Created:", pdf_file, "and", json_file)

    ok_pdf = upload_to_gdrive(pdf_file)
    ok_json = upload_to_gdrive(json_file)
    print("Uploaded to Drive -> PDF:", ok_pdf, "| JSON:", ok_json)
