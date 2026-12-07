"""Fail when UI catalogs diverge or a referenced translation key is missing."""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[1]
LOCALES = ROOT / "src" / "local_meeting_ai" / "web" / "static" / "locales"
SCRIPTS = ROOT / "src" / "local_meeting_ai" / "web" / "static" / "js"
TEMPLATES = ROOT / "src" / "local_meeting_ai" / "web" / "templates"
KEY_USE = re.compile(r'(?:Meet2Notes\.)?\bt\("([^"]+)"')
TEMPLATE_KEY_USE = re.compile(r'\bdata-i18n(?:-[\w-]+)?="([^"]+)"')
PLACEHOLDER = re.compile(r"\{\w+\}")
TECHNICAL_LITERALS = {
    ".venv",
    "0%",
    "00:00",
    "404",
    "English",
    "Meet2Notes",
    "\N{MULTIPLICATION SIGN}",
    "\N{EM DASH}",
    "\N{CHECK MARK}",
    "http://127.0.0.1:11434",
    "http://127.0.0.1:8080/v1",
    "https://automation.example.com/meet2notes",
}
IMMUTABLE_UI_TERMS = {
    "RAG",
    "Webhook",
    "Webhooks",
    "Plugin",
    "Plugins",
    "Prompt",
    "Faster Whisper",
    "Word",
    "Markdown",
}


def load_catalogs() -> dict[str, dict[str, object]]:
    catalogs = {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in LOCALES.glob("*.json")
        if path.stem != "index"
    }
    if "en" not in catalogs:
        raise RuntimeError("The English source catalog is required")
    return catalogs


class VisibleTemplateLiterals(HTMLParser):
    ignored: ClassVar[frozenset[str]] = frozenset({"script", "style", "svg", "path"})
    attributes: ClassVar[frozenset[str]] = frozenset(
        {"title", "aria-label", "placeholder"}
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.values: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack.append(tag)
        if not any(item in self.ignored for item in self.stack):
            self.values.update(
                value.strip()
                for name, value in attrs
                if name in self.attributes and value and "{{" not in value
            )

    def handle_endtag(self, tag: str) -> None:
        if self.stack:
            self.stack.pop()

    def handle_data(self, data: str) -> None:
        value = " ".join(data.split())
        ignored = any(item in self.ignored for item in self.stack)
        if value and "{{" not in value and "{%" not in value and not ignored:
            self.values.add(value)


def main() -> int:
    catalogs = load_catalogs()
    source_keys = set(catalogs["en"]) - {"literal"}
    errors: list[str] = []
    indexed_locales = json.loads((LOCALES / "index.json").read_text(encoding="utf-8"))
    if set(indexed_locales) != set(catalogs):
        errors.append("index.json must list every locale catalog exactly once")

    for locale, catalog in sorted(catalogs.items()):
        keys = set(catalog) - {"literal"}
        missing = sorted(source_keys - keys)
        extra = sorted(keys - source_keys)
        if missing:
            errors.append(f"{locale}: missing keys: {', '.join(missing)}")
        if extra:
            errors.append(f"{locale}: unexpected keys: {', '.join(extra)}")
        for key in sorted(source_keys & keys):
            source = catalogs["en"][key]
            translated = catalog[key]
            if isinstance(source, str) and isinstance(translated, str):
                if set(PLACEHOLDER.findall(source)) != set(PLACEHOLDER.findall(translated)):
                    errors.append(f"{locale}: {key} must preserve its placeholders")
            elif isinstance(source, dict) and isinstance(translated, dict):
                if translated.get("other") is None or any(
                    set(PLACEHOLDER.findall(text))
                    != set(PLACEHOLDER.findall(source.get(form, source["other"])))
                    for form, text in translated.items()
                ):
                    errors.append(f"{locale}: {key} must preserve its plural placeholders")
            else:
                errors.append(f"{locale}: {key} has an invalid translation format")
        if locale != "en":
            missing_literals = sorted(
                set(catalogs["en"].get("literal", {})) - set(catalog.get("literal", {}))
            )
            if missing_literals:
                errors.append(f"{locale}: {len(missing_literals)} missing literal translations")
        immutable_mismatches = sorted(
            term for term in IMMUTABLE_UI_TERMS if catalog.get("literal", {}).get(term) != term
        )
        if immutable_mismatches:
            errors.append(
                f"{locale}: immutable UI terms changed: {', '.join(immutable_mismatches)}"
            )

    used_keys = {
        key
        for script in SCRIPTS.glob("*.js")
        for key in KEY_USE.findall(script.read_text(encoding="utf-8"))
    }
    absent = sorted(used_keys - source_keys)
    if absent:
        errors.append(
            "translation keys used by JavaScript but absent from en.json: "
            + ", ".join(absent)
        )

    collector = VisibleTemplateLiterals()
    for template in TEMPLATES.glob("*.html"):
        source = template.read_text(encoding="utf-8")
        collector.feed(source)
        missing_keys = sorted(set(TEMPLATE_KEY_USE.findall(source)) - source_keys)
        if missing_keys:
            errors.append(f"{template.name}: missing translation keys: {', '.join(missing_keys)}")
    literals = set(catalogs["en"].get("literal", {}))
    untranslated = sorted(
        value
        for value in collector.values
        if value not in literals and value not in TECHNICAL_LITERALS
    )
    if untranslated:
        errors.append(f"visible template literals absent from en.json: {', '.join(untranslated)}")

    if errors:
        print("UI internationalization check failed:", *errors, sep="\n- ")
        return 1
    print(
        "UI internationalization check passed "
        f"({len(catalogs)} locales, {len(source_keys)} keys)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
