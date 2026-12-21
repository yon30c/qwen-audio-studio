from __future__ import annotations

import re


def _sentence_units(text: str) -> list[tuple[int, str]]:
    units: list[tuple[int, str]] = []
    start = 0
    i = 0
    closers = "\"'»”’)]}"
    while i < len(text):
        if text[i] in ".!?…" and (i + 1 == len(text) or text[i + 1].isspace() or text[i + 1] in closers):
            end = i + 1
            while end < len(text) and text[end] in closers:
                end += 1
            if end == len(text) or text[end].isspace():
                while end < len(text) and text[end].isspace():
                    end += 1
                if end > start:
                    units.append((start, text[start:end]))
                start = end
                i = end
                continue
        i += 1
    if start < len(text):
        units.append((start, text[start:]))
    return [(offset, unit) for offset, unit in units if unit]


def _word_units(offset: int, text: str) -> list[tuple[int, str]]:
    return [(offset + match.start(), match.group()) for match in re.finditer(r"\S+\s*", text)]


def split_with_token_limit(text: str, target_tokens: int, count_tokens) -> list[tuple[str, int]]:
    """Split only at sentence boundaries until a sentence itself exceeds the real model budget."""
    if not text.strip():
        return []
    if target_tokens < 1:
        raise ValueError("El tamaño objetivo debe ser mayor que cero.")

    units = _sentence_units(text)
    unit_counts: list[int] = []
    for start in range(0, len(units), 128):
        unit_counts.extend(count_tokens([unit for _, unit in units[start : start + 128]]))

    groups: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    current_count = 0
    for unit, count in zip(units, unit_counts, strict=True):
        if current and current_count + count > target_tokens:
            groups.append(current)
            current = []
            current_count = 0
        current.append(unit)
        current_count += count
        if count > target_tokens:
            groups.append(current)
            current = []
            current_count = 0
    if current:
        groups.append(current)

    final: list[tuple[int, str, int]] = []
    while groups:
        batch_groups = groups[:128]
        groups = groups[128:]
        batch_texts = ["".join(unit for _, unit in group) for group in batch_groups]
        exact_counts = count_tokens(batch_texts)
        for group, combined, exact_count in zip(batch_groups, batch_texts, exact_counts, strict=True):
            if exact_count <= target_tokens:
                final.append((group[0][0], combined, exact_count))
                continue
            if len(group) > 1:
                halfway = max(1, len(group) // 2)
                groups.insert(0, group[halfway:])
                groups.insert(0, group[:halfway])
                continue
            words = _word_units(group[0][0], group[0][1])
            if len(words) <= 1:
                raise ValueError(
                    "Una palabra o unidad indivisible excede el límite de tokens del modelo; revisa ese fragmento."
                )
            word_counts: list[int] = []
            for start in range(0, len(words), 128):
                word_counts.extend(count_tokens([word for _, word in words[start : start + 128]]))
            word_groups: list[list[tuple[int, str]]] = []
            word_current: list[tuple[int, str]] = []
            word_total = 0
            for word, count in zip(words, word_counts, strict=True):
                if count > target_tokens:
                    raise ValueError("Una palabra excede el límite de tokens del modelo y no se puede segmentar más.")
                if word_current and word_total + count > target_tokens:
                    word_groups.append(word_current)
                    word_current = []
                    word_total = 0
                word_current.append(word)
                word_total += count
            if word_current:
                word_groups.append(word_current)
            groups[0:0] = word_groups

    result = [(combined, count) for _, combined, count in sorted(final, key=lambda item: item[0])]
    if "".join(fragment for fragment, _ in result) != text:
        raise RuntimeError("La segmentación alteró el texto; no se guardaron los fragmentos.")
    if any(count > target_tokens for _, count in result):
        raise RuntimeError("La segmentación produjo un fragmento por encima del límite.")
    return result
