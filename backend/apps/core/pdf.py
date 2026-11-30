"""PDF rendering adapter (DECISIONS D-032).

WeasyPrint needs Pango/GTK system libraries, which the Docker image installs. Where they are
missing (some developer machines, tests) `PDF_BACKEND = "html"` stores the rendered HTML
instead, so every flow still works and the document can be opened in a browser.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings


@dataclass(frozen=True)
class Rendered:
    content: bytes
    content_type: str
    extension: str


def render(html: str) -> Rendered:
    backend = getattr(settings, "PDF_BACKEND", "weasyprint")
    if backend == "weasyprint":
        try:
            from weasyprint import HTML
        except OSError:  # system libraries missing: fall back rather than fail payroll
            backend = "html"
        else:
            return Rendered(HTML(string=html).write_pdf(), "application/pdf", ".pdf")
    return Rendered(html.encode("utf-8"), "text/html; charset=utf-8", ".html")


def rupees_in_words(amount: object) -> str:
    """Indian numbering: 1,23,45,678.50 -> 'One Crore Twenty Three Lakh ... and Fifty Paise Only'."""
    from decimal import ROUND_HALF_UP, Decimal

    value = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    negative = value < 0
    value = abs(value)
    rupees = int(value)
    paise = int((value - rupees) * 100)
    ones = (
        "",
        "One",
        "Two",
        "Three",
        "Four",
        "Five",
        "Six",
        "Seven",
        "Eight",
        "Nine",
        "Ten",
        "Eleven",
        "Twelve",
        "Thirteen",
        "Fourteen",
        "Fifteen",
        "Sixteen",
        "Seventeen",
        "Eighteen",
        "Nineteen",
    )
    tens = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety")

    def two(n: int) -> str:
        return ones[n] if n < 20 else f"{tens[n // 10]} {ones[n % 10]}".strip()

    def three(n: int) -> str:
        hundred, rest = divmod(n, 100)
        parts = [f"{ones[hundred]} Hundred"] if hundred else []
        if rest:
            parts.append(two(rest))
        return " ".join(parts)

    def words(n: int) -> str:
        if n == 0:
            return "Zero"
        parts = []
        crore, n = divmod(n, 10_000_000)
        lakh, n = divmod(n, 100_000)
        thousand, n = divmod(n, 1000)
        if crore:
            parts.append(f"{words(crore)} Crore")
        if lakh:
            parts.append(f"{two(lakh)} Lakh")
        if thousand:
            parts.append(f"{two(thousand)} Thousand")
        if n:
            parts.append(three(n))
        return " ".join(parts)

    text = f"Rupees {words(rupees)}"
    if paise:
        text += f" and {two(paise)} Paise"
    return ("Minus " if negative else "") + text + " Only"
