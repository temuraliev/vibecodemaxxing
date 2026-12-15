"""Search UI UX Pro Max locally for one design question. No project files are needed."""

import argparse
import json
import runpy
from pathlib import Path


CATALOG = Path(__file__).resolve().parents[1] / "vendor/ui-ux-pro-max"
# Only return design facts and suggestions. Leave code, imports and prompts in the CSV.
FIELDS = {
    "product": ("Product Type", "Primary Style Recommendation", "Secondary Styles",
                "Landing Page Pattern", "Color Palette Focus"),
    "style": ("Style ID", "Style Category", "Best For", "Keywords", "Primary Colors",
              "Effects & Animation", "Accessibility"),
    "color": ("Product Type", "Background", "Foreground", "Primary", "On Primary",
              "Accent", "On Accent", "Notes"),
    "typography": ("Font Pairing Name", "Heading Font", "Body Font", "Best For", "Notes"),
    "landing": ("Pattern Name", "Section Order", "Primary CTA Placement", "Color Strategy"),
    "ux": ("Issue", "Platform", "Description", "Do", "Don't", "Severity"),
    "web": ("Issue", "Platform", "Description", "Do", "Don't", "Severity"),
    "chart": ("Data Type", "Best Chart Type", "When to Use", "When NOT to Use", "A11y Fallback"),
    "icons": ("Icon Name", "Library", "Usage", "Allowed Contexts"),
    "gsap": ("Category", "Trigger", "Intensity Tier", "Do", "Don't", "Performance Notes"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("domain", choices=FIELDS)
    parser.add_argument("query", help="Short English keywords, e.g. 'keyboard focus'")
    parser.add_argument("--limit", type=int, choices=range(1, 6), default=3)
    args = parser.parse_args()
    query = args.query.strip()
    if not query:
        parser.error("Provide a non-empty query")
    try:
        search = runpy.run_path(str(CATALOG / "scripts/core.py"))["search"]
        response = search(query, domain=args.domain, max_results=args.limit)
    except (OSError, ValueError) as exc:
        parser.error(f"Cannot load local catalogue: {exc}")
    if "error" in response:
        parser.error(response["error"])
    response["results"] = [
        {key: row[key] for key in FIELDS[args.domain] if row.get(key)}
        for row in response["results"]
    ]
    response["source"] = "UI UX Pro Max v2.15.0"
    print(json.dumps(response, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
