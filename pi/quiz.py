"""Quiz engine for VanGogh Box (two-way Q&A decks and sign-language video clips).

Supports:
- JSON Q&A decks under `config.data_dir` (e.g., `pi/quiz_data/nato.json`).
- A sign-language video deck loaded from `config.media_dir/signs.json` if present,
  otherwise auto-discovered from `.mp4`, `.mov`, and `.webm` files in `config.media_dir`.
- Leitner-style spaced repetition backed by `StateStore` (`quiz_stats` table).
"""

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import random
import re
import time
from typing import Any
from urllib.parse import quote

from store import StateStore

OnQuizLog = Callable[[str], None]

ALLOWED_MEDIA_EXTS: frozenset[str] = frozenset({".mp4", ".mov", ".webm"})
_DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "quiz_data"
_DEFAULT_MEDIA_DIR = Path("/var/lib/vangogh-box/quiz_media/signs")
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(value: str) -> str:
    slug = _SLUG_RE.sub("-", value.strip().lower()).strip("-")
    return slug or "item"


def _humanize_stem(stem: str) -> str:
    text = stem.replace("_", " ").replace("-", " ").strip()
    text = re.sub(r"\s+", " ", text)
    if not text:
        return stem
    return text.title() if text.isupper() or text.islower() else text


@dataclass(frozen=True)
class QuizConfig:
    """Configuration for quiz deck discovery and media resolution."""

    data_dir: str = str(_DEFAULT_DATA_DIR)
    media_dir: str = str(_DEFAULT_MEDIA_DIR)
    signs_deck_id: str = "signs"
    signs_deck_label: str = "ASL Signs"


@dataclass(frozen=True)
class _QuizItem:
    id: str
    prompt: str = ""
    answer: str = ""
    word: str = ""
    file: str = ""
    notes: str = ""


@dataclass(frozen=True)
class _QuizDeck:
    id: str
    label: str
    deck_type: str  # "qa" | "video"
    modes: dict[str, dict[str, str]]
    items: tuple[_QuizItem, ...]


class QuizManager:
    """Manages quiz decks, spaced-repetition selection, grading, and safe media lookup."""

    def __init__(
        self,
        store: StateStore,
        config: QuizConfig | None = None,
        on_log: OnQuizLog | None = None,
    ) -> None:
        self.store = store
        self.config = config or QuizConfig()
        self.on_log = on_log
        self._decks: dict[str, _QuizDeck] = {}
        self.reload()

    def reload(self) -> str:
        """Load JSON Q&A decks and the sign-language video deck from disk."""
        decks: dict[str, _QuizDeck] = {}

        data_dir = Path(self.config.data_dir)
        if data_dir.is_dir():
            for json_path in sorted(data_dir.glob("*.json")):
                deck = self._load_qa_deck(json_path)
                if deck is not None:
                    decks[deck.id] = deck

        signs_deck = self._load_signs_deck()
        decks[signs_deck.id] = signs_deck

        self._decks = decks
        total_items = sum(len(d.items) for d in decks.values())
        summary = f"{len(decks)} decks, {total_items} items"
        return summary

    def _load_qa_deck(self, path: Path) -> _QuizDeck | None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            self._log(f"Failed reading quiz deck {path.name}: {exc}")
            return None
        if not isinstance(raw, dict):
            return None
        deck_id = str(raw.get("id") or _slugify(path.stem)).strip()
        label = str(raw.get("label") or deck_id.upper()).strip()
        raw_items = raw.get("items")
        if not isinstance(raw_items, list):
            return None

        items: list[_QuizItem] = []
        seen_ids: set[str] = set()
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            prompt = str(entry.get("prompt", "")).strip()
            answer = str(entry.get("answer", "")).strip()
            if not prompt or not answer:
                continue
            item_id = str(entry.get("id") or _slugify(prompt)).strip()
            if not item_id or item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            items.append(
                _QuizItem(
                    id=item_id,
                    prompt=prompt,
                    answer=answer,
                    notes=str(entry.get("notes", "")).strip(),
                )
            )
        if not items:
            return None

        raw_modes = raw.get("modes")
        if isinstance(raw_modes, dict) and "forward" in raw_modes and "reverse" in raw_modes:
            modes = {
                "forward": dict(raw_modes["forward"]),
                "reverse": dict(raw_modes["reverse"]),
            }
        else:
            modes = {
                "forward": {
                    "label": "Front → Back",
                    "prompt_label": "Prompt",
                    "answer_label": "Answer",
                },
                "reverse": {
                    "label": "Back → Front",
                    "prompt_label": "Prompt",
                    "answer_label": "Answer",
                },
            }

        return _QuizDeck(
            id=deck_id,
            label=label,
            deck_type="qa",
            modes=modes,
            items=tuple(items),
        )

    def _load_signs_deck(self) -> _QuizDeck:
        media_dir = Path(self.config.media_dir)
        modes = {
            "forward": {
                "label": "Watch → Word",
                "prompt_label": "Watch Sign",
                "answer_label": "Word",
            },
            "reverse": {
                "label": "Word → Sign",
                "prompt_label": "Make Sign",
                "answer_label": "Reference Clip",
            },
        }
        manifest_path = media_dir / "signs.json"
        if manifest_path.is_file():
            items = self._load_signs_manifest(manifest_path)
        elif media_dir.is_dir():
            items = self._discover_signs_dir(media_dir)
        else:
            items = []

        return _QuizDeck(
            id=self.config.signs_deck_id,
            label=self.config.signs_deck_label,
            deck_type="video",
            modes=modes,
            items=tuple(items),
        )

    def _load_signs_manifest(self, manifest_path: Path) -> list[_QuizItem]:
        """Load sign-language quiz items from a `signs.json` manifest file."""
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            self._log(f"Failed reading signs.json: {exc}")
            return []

        raw_items = raw.get("items", raw) if isinstance(raw, dict) else raw
        if not isinstance(raw_items, list):
            return []

        items: list[_QuizItem] = []
        seen_ids: set[str] = set()
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            filename = str(entry.get("file", "")).strip()
            word = str(entry.get("word") or entry.get("label") or "").strip()
            if not filename or not word:
                continue
            if Path(filename).suffix.lower() not in ALLOWED_MEDIA_EXTS:
                continue
            if self.resolve_media_path(filename) is None:
                continue
            item_id = str(entry.get("id") or _slugify(word)).strip()
            if not item_id or item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            items.append(
                _QuizItem(
                    id=item_id,
                    word=word,
                    file=Path(filename).name,
                    notes=str(entry.get("notes", "")).strip(),
                )
            )
        return items

    def _discover_signs_dir(self, media_dir: Path) -> list[_QuizItem]:
        """Auto-discover sign-language video files when no `signs.json` manifest exists."""
        items: list[_QuizItem] = []
        seen_ids: set[str] = set()
        for child in sorted(media_dir.iterdir()):
            if not child.is_file() or child.suffix.lower() not in ALLOWED_MEDIA_EXTS:
                continue
            word = _humanize_stem(child.stem)
            base_id = _slugify(child.stem)
            item_id = base_id
            idx = 2
            while item_id in seen_ids:
                item_id = f"{base_id}-{idx}"
                idx += 1
            seen_ids.add(item_id)
            items.append(_QuizItem(id=item_id, word=word, file=child.name))
        return items

    def list_decks(self, now: float | None = None) -> list[dict[str, Any]]:
        """Return metadata and aggregated Leitner progress for all loaded decks."""
        ts_now = time.time() if now is None else now
        out: list[dict[str, Any]] = []
        for deck in self._decks.values():
            stats_map = self.store.get_quiz_stats(deck.id)
            due = 0
            seen = 0
            correct = 0
            wrong = 0
            for item in deck.items:
                st = stats_map.get(item.id)
                if st is None:
                    due += 1
                    continue
                if st["seen"] > 0:
                    seen += 1
                correct += st["correct"]
                wrong += st["wrong"]
                if st["due_at"] <= ts_now:
                    due += 1
            out.append(
                {
                    "id": deck.id,
                    "label": deck.label,
                    "type": deck.deck_type,
                    "total": len(deck.items),
                    "due": due,
                    "seen": seen,
                    "correct": correct,
                    "wrong": wrong,
                    "modes": deck.modes,
                }
            )
        return out

    def next_card(
        self,
        deck_id: str,
        mode: str = "forward",
        exclude_id: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """Select the next due or least-seen item and format it for `mode`."""
        deck = self._decks.get(deck_id)
        if deck is None or not deck.items:
            return None
        safe_mode = "reverse" if mode == "reverse" else "forward"
        ts_now = time.time() if now is None else now
        stats_map = self.store.get_quiz_stats(deck.id)

        candidates = list(deck.items)
        if exclude_id and len(candidates) > 1:
            filtered = [item for item in candidates if item.id != exclude_id]
            if filtered:
                candidates = filtered

        due_items: list[tuple[float, int, _QuizItem]] = []
        upcoming_items: list[tuple[float, int, _QuizItem]] = []
        for item in candidates:
            st = stats_map.get(item.id)
            if st is None:
                due_items.append((0.0, 0, item))
            elif st["due_at"] <= ts_now:
                due_items.append((st["due_at"], st["seen"], item))
            else:
                upcoming_items.append((st["due_at"], st["seen"], item))

        chosen = self._pick_next_item(due_items, upcoming_items)

        st = stats_map.get(
            chosen.id,
            {
                "seen": 0,
                "correct": 0,
                "wrong": 0,
                "streak": 0,
                "last_seen": 0.0,
                "due_at": 0.0,
            },
        )
        mode_meta = deck.modes[safe_mode]
        due_count = sum(
            1
            for item in deck.items
            if item.id not in stats_map or stats_map[item.id]["due_at"] <= ts_now
        )

        card: dict[str, Any] = {
            "deck": deck.id,
            "deck_label": deck.label,
            "type": deck.deck_type,
            "mode": safe_mode,
            "mode_label": mode_meta.get("label", safe_mode),
            "prompt_label": mode_meta.get("prompt_label", "Prompt"),
            "answer_label": mode_meta.get("answer_label", "Answer"),
            "item_id": chosen.id,
            "notes": chosen.notes,
            "stats": st,
            "deck_total": len(deck.items),
            "deck_due": due_count,
        }

        if deck.deck_type == "video":
            media_url = f"/quiz/media/{quote(chosen.file)}"
            if safe_mode == "forward":
                card["prompt_text"] = ""
                card["prompt_video"] = media_url
                card["answer_text"] = chosen.word
                card["answer_video"] = ""
            else:
                card["prompt_text"] = chosen.word
                card["prompt_video"] = ""
                card["answer_text"] = ""
                card["answer_video"] = media_url
        else:
            if safe_mode == "forward":
                card["prompt_text"] = chosen.prompt
                card["answer_text"] = chosen.answer
            else:
                card["prompt_text"] = chosen.answer
                card["answer_text"] = chosen.prompt
            card["prompt_video"] = ""
            card["answer_video"] = ""

        return card

    @staticmethod
    def _pick_next_item(
        due_items: list[tuple[float, int, _QuizItem]],
        upcoming_items: list[tuple[float, int, _QuizItem]],
    ) -> _QuizItem:
        """Choose the next card, preferring unseen items, then most-overdue cards."""
        if due_items:
            unseen = [item for _due_at, seen, item in due_items if seen == 0]
            if unseen:
                return random.choice(unseen)
            due_items.sort(key=lambda entry: (entry[0], entry[1]))
            return random.choice([item for _, _, item in due_items[:3]])
        upcoming_items.sort(key=lambda entry: (entry[0], entry[1]))
        return random.choice([item for _, _, item in upcoming_items[:3]])

    def answer(
        self,
        deck_id: str,
        item_id: str,
        is_correct: bool,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """Record a self-graded answer for a valid deck/item pair."""
        deck = self._decks.get(deck_id)
        if deck is None:
            return None
        if not any(item.id == item_id for item in deck.items):
            return None
        stats = self.store.record_quiz_answer(
            deck=deck_id,
            item_id=item_id,
            is_correct=bool(is_correct),
            now=now,
        )
        return {
            "deck": deck_id,
            "item_id": item_id,
            "correct": bool(is_correct),
            "stats": stats,
        }

    def resolve_media_path(self, filename: str) -> Path | None:
        """Resolve a video filename safely inside `config.media_dir`."""
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            return None
        candidate_name = Path(filename).name
        if Path(candidate_name).suffix.lower() not in ALLOWED_MEDIA_EXTS:
            return None
        base_dir = Path(self.config.media_dir).resolve()
        try:
            resolved = (base_dir / candidate_name).resolve()
            resolved.relative_to(base_dir)
        except Exception:
            return None
        if not resolved.is_file():
            return None
        return resolved

    def _log(self, message: str) -> None:
        if self.on_log is None:
            return
        try:
            self.on_log(message)
        except Exception:
            pass
