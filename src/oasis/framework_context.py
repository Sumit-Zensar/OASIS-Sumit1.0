from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FrameworkContextSection:
    kind: str
    source: str
    content: str


def framework_context_sections(context: str) -> list[FrameworkContextSection]:
    sections: list[FrameworkContextSection] = []
    current_kind: str | None = None
    current_source: str | None = None
    current_lines: list[str] = []

    def finish_section() -> None:
        if current_kind and current_source and current_lines:
            sections.append(FrameworkContextSection(
                kind=current_kind,
                source=current_source,
                content="\n".join(current_lines).rstrip(),
            ))

    for line in context.splitlines():
        if line.startswith("[") and line.endswith("]") and "| source:" in line:
            finish_section()
            header = line[1:-1]
            kind_label, _, source = header.partition("| source:")
            kind, separator, _ = kind_label.partition(":")
            current_kind = kind.strip() if separator else None
            current_source = source.strip() or None
            current_lines = [line]
        elif current_kind and current_source:
            current_lines.append(line)

    finish_section()
    return sections


def framework_context_for_sources(context: str, source_paths: list[str] | set[str]) -> str:
    allowed_sources = {path.replace("\\", "/") for path in source_paths}
    return "\n\n".join(
        section.content
        for section in framework_context_sections(context)
        if section.source.replace("\\", "/") in allowed_sources
    )


def compact_framework_context(
    context: str,
    source_paths: list[str] | set[str],
    max_characters: int,
) -> tuple[str, list[str]]:
    allowed_sources = {path.replace("\\", "/") for path in source_paths}
    selected: list[str] = []
    selected_sources: list[str] = []
    used_characters = 0
    source_priority = {
        path.replace("\\", "/"): index
        for index, path in enumerate(source_paths)
    }
    sections = framework_context_sections(context)
    sections = [
        section
        for _, section in sorted(
            enumerate(sections),
            key=lambda item: (
                source_priority.get(item[1].source.replace("\\", "/"), len(source_priority)),
                item[0],
            ),
        )
    ]

    for section in sections:
        source = section.source.replace("\\", "/")
        if source not in allowed_sources:
            continue
        separator = "\n\n" if selected else ""
        remaining = max_characters - used_characters - len(separator)
        if len(section.content) <= remaining:
            selected.append(section.content)
            used_characters += len(separator) + len(section.content)
            if source not in selected_sources:
                selected_sources.append(source)
            continue

        marker = "\n[Excerpt abbreviated to fit the model context budget.]"
        header, _, body = section.content.partition("\n")
        body_budget = remaining - len(header) - len(marker) - 1
        if body_budget > 0:
            excerpt = body[:body_budget].rsplit("\n", 1)[0].rstrip()
            if not excerpt:
                excerpt = body[:body_budget].rstrip()
            if excerpt:
                selected.append(f"{header}\n{excerpt}{marker}")
                if source not in selected_sources:
                    selected_sources.append(source)
        break

    return "\n\n".join(selected), selected_sources
