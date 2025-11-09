# UltDex 5.0 (Modular) - dex.py
# -------------------------------------------------------------
# This is the user's full working version, now with a new "📂 Open Folder" button beside the Tags field.
# Clicking the button opens the current Pokémon's species or form folder in Windows Explorer.
# No other functionality has been changed.

# dexviewer3_fast.py (modular I/O edition)
# Drop-in for UltDex 4.0 — GUI unchanged; ONLY data reading/writing changed to modular folders.
#
# - Loads species from ./dex/<DexID_Species or NameOnly>/entry.json
# - Loads forms recursively from ./dex/.../forms/<n#formname>/entry.json
# - Saves back to each entry.json (creates folders for new species/forms)
# - Icons/sprites/type chips behavior, filters, and all UI remain identical to the original
#
# Notes: We retain the original class & method names so your buttons/signals still work:
#   add_species, add_form, delete_entry, save_changes

import json, os, sys, re, uuid, shutil, subprocess
from copy import deepcopy
from typing import List, Optional, Tuple

from PySide6.QtWidgets import (
    QApplication, QWidget, QSplitter, QVBoxLayout, QHBoxLayout, QTreeWidget, QTreeWidgetItem,
    QPushButton, QLineEdit, QMessageBox, QLabel, QComboBox, QTextEdit, QFormLayout, QFrame,
    QFileDialog, QCheckBox, QSpinBox, QDialog, QListWidget, QDialogButtonBox, QVBoxLayout, QLabel, QListWidgetItem, QInputDialog, QSizePolicy
)
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QColor, QPixmap, QFont, QPainter
from collections import deque, defaultdict

# -------------------- paths --------------------
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
DEX_DIR = os.path.join(ROOT_DIR, "dex")  # NEW: modular data root
ASSETS_DIR = os.path.join(ROOT_DIR, "assets")                  # unchanged (icons/types resolution uses these)
ASSETS_SPRITES = os.path.join(ROOT_DIR, "assets", "sprites")
ASSETS_ICONS = os.path.join(ROOT_DIR, "assets", "icons")
ASSETS_TYPES = os.path.join(ROOT_DIR, "assets", "types")
DATA_DIR = os.path.join(ROOT_DIR, "data")
EVOS_FILE = os.path.join(DATA_DIR, "evolutions.json")

REGIONS = [
    "Kanto", "Johto", "Hoenn", "Sinnoh", "Unova",
    "Kalos", "Alola", "Galar", "Hisui", "Paldea", "Kitakami",
    "Unknown Regions"
]

TAG_CHOICES = ["Mega", "GMax", "Regional Form", "Event", "Unique Indivudual"]


class ClickableFormBox(QFrame):
    """Small clickable widget representing a form sprite + label."""
    clicked = Signal(str)

    def __init__(self, form_path: str, pixmap: QPixmap, name: str, parent=None):
        super().__init__(parent)
        self.form_path = form_path
        self.setFrameShape(QFrame.StyledPanel)
        self.setStyleSheet("""
            QFrame {
                border: 1px solid #ccc;
                border-radius: 6px;
                background: white;
            }
            QFrame:hover {
                border-color: #888;
                background: #f4f4f4;
            }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(2)

        sprite_label = QLabel()
        sprite_label.setPixmap(pixmap)
        sprite_label.setAlignment(Qt.AlignCenter)
        sprite_label.setFixedSize(64, 64)
        layout.addWidget(sprite_label, alignment=Qt.AlignCenter)

        name_label = QLabel(name)
        name_label.setAlignment(Qt.AlignHCenter)
        name_label.setStyleSheet("font-size:9pt; color:#333;")
        layout.addWidget(name_label, alignment=Qt.AlignCenter)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.form_path)
        super().mousePressEvent(event)


def ensure_dirs():
    os.makedirs(ASSETS_SPRITES, exist_ok=True)
    os.makedirs(ASSETS_ICONS, exist_ok=True)
    os.makedirs(ASSETS_TYPES, exist_ok=True)
    os.makedirs(DEX_DIR, exist_ok=True)  # ensure modular root exists

def sanitize_filename(name: str) -> str:
    base = (name or "").strip().lower()
    base = base.replace("♀", "f").replace("♂", "m")
    base = base.replace("’", "").replace("'", "")
    base = re.sub(r"[^\w\-\s\.]", "", base, flags=re.UNICODE)
    base = re.sub(r"\s+", "_", base)
    return base

def _resolve_icon_for_folder(folder: str) -> str:
    """Prefer local sprites/icon.png then sprites/sprite.png, fall back to assets/icons/000.png if present."""
    cand1 = os.path.join(folder, "sprites", "icon.png")
    cand2 = os.path.join(folder, "sprites", "sprite.png")
    if os.path.isfile(cand1): return cand1
    if os.path.isfile(cand2): return cand2
    fallback = os.path.join(ASSETS_ICONS, "000.png")
    return fallback if os.path.isfile(fallback) else cand1  # may be missing; UI handles null pixmap


ALLOWED_IMG_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")

def _find_local_sprite(entry: dict) -> str | None:
    """Return a local sprite path from ./images/sprite/, preferring '-female' when appropriate."""
    entry_path = entry.get("__path", "")
    if not entry_path or not os.path.isfile(entry_path):
        return None

    sprite_dir = os.path.join(os.path.dirname(entry_path), "images", "sprite")
    if not os.path.isdir(sprite_dir):
        return None

    files = [f for f in os.listdir(sprite_dir) if f.lower().endswith(ALLOWED_IMG_EXTS)]
    if not files:
        return None

    form_name = (entry.get("FormName", "") or "").lower()
    wants_female = (
        "female" in form_name
        or (entry.get("Gender", "") or "").lower() == "female"
        or ("Female" in (entry.get("Tags") or []))
    )

    female_candidates = [os.path.join(sprite_dir, f) for f in files if "-female" in f.lower()]
    base_candidates   = [os.path.join(sprite_dir, f) for f in files if "-female" not in f.lower()]

    if wants_female and female_candidates:
        return female_candidates[0]
    if base_candidates:
        return base_candidates[0]
    return female_candidates[0] if female_candidates else None

def _find_local_icon(entry: dict) -> str | None:
    """Return a local icon path from ./images/icon/, preferring '-female' when appropriate."""
    entry_path = entry.get("__path", "")
    if not entry_path or not os.path.isfile(entry_path):
        return None

    icon_dir = os.path.join(os.path.dirname(entry_path), "images", "icon")
    if not os.path.isdir(icon_dir):
        return None

    files = [f for f in os.listdir(icon_dir) if f.lower().endswith(ALLOWED_IMG_EXTS)]
    if not files:
        return None

    form_name = (entry.get("FormName", "") or "").lower()
    wants_female = (
        "female" in form_name
        or (entry.get("Gender", "") or "").lower() == "female"
        or ("Female" in (entry.get("Tags") or []))
    )

    female_candidates = [os.path.join(icon_dir, f) for f in files if "-female" in f.lower()]
    base_candidates   = [os.path.join(icon_dir, f) for f in files if "-female" not in f.lower()]

    if wants_female and female_candidates:
        return female_candidates[0]
    if base_candidates:
        return base_candidates[0]
    return female_candidates[0] if female_candidates else None

def natural_form_key(path: str) -> int:
    m = re.match(r"^(\d+)[#_]", os.path.basename(path))
    return int(m.group(1)) if m else 999999

class IconLabel(QLabel):
    """A QLabel that centers a pixmap and allows drawing outside its widget bounds."""
    def paintEvent(self, event):
        if not self.pixmap():
            return super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
        pix = self.pixmap()
        x = (self.width() - pix.width()) // 2
        y = (self.height() - pix.height()) // 2
        painter.drawPixmap(x, y, pix)
        painter.end()

# -------------------- Modular I/O helpers --------------------
def _read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[ERROR] JSON parse failed for {path}: {e}")
        return {}

def _write_json(path: str, data: dict) -> bool:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        print(f"[ERROR] JSON write failed for {path}: {e}")
        return False

def _list_dirs(path: str) -> List[str]:
    try:
        return [os.path.join(path, d) for d in os.listdir(path)
                if os.path.isdir(os.path.join(path, d))]
    except Exception as e:
        print(f"[ERROR] Cannot list {path}: {e}")
        return []
    
def _read_texts_from_dir(folder: str) -> list[str]:
    """Return list of text contents (or filenames) from a given directory."""
    if not os.path.isdir(folder):
        return []
    out = []
    for fn in sorted(os.listdir(folder)):
        path = os.path.join(folder, fn)
        if not os.path.isfile(path):
            continue
        if fn.lower().endswith((".txt", ".json")):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    text = f.read().strip()
                if text:
                    out.append(f"{fn}:\n{text}")
            except Exception as e:
                out.append(f"{fn}: [Error reading file: {e}]")
    return out

def _resolve_sprite_candidates(self, entry: dict, fallback_species: str = "") -> list[str]:
    """Original sprite resolver using assets/sprites, now preferring local images/sprite first."""
    candidates: list[str] = []

    # ⭐ Prefer local modular sprite if present
    local = _find_local_sprite(entry)
    if local:
        candidates.append(local)

    # Existing manual override
    spr = entry.get("Sprite", "")
    if spr:
        candidate = spr if os.path.isabs(spr) else os.path.join(ROOT_DIR, spr)
        if self._exists(candidate):
            candidates.append(candidate)

    # …keep the rest of your original logic here (species/form -> assets/sprites)
    # (Your current sanitize(), suffix logic, and extension loop remain unchanged)
    def sanitize(name: str) -> str:
        base = (name or "").strip().lower()
        base = base.replace("♀", "f").replace("♂", "m")
        base = base.replace("’", "").replace("'", "")
        base = re.sub(r"[^\w\-\s\.]", "", base, flags=re.UNICODE)
        base = re.sub(r"\s+", "_", base)
        return base

    species = entry.get("Species") or fallback_species or ""
    base = sanitize(species)
    formname = (entry.get("FormName", "") or "").lower()

    suffix = ""
    if "mega " in formname:
        if "mega x" in formname: suffix = "-mega-x"
        elif "mega y" in formname: suffix = "-mega-y"
        else: suffix = "-mega"
    elif "gigantamax" in formname or "gmax" in formname:
        suffix = "-gmax"
    elif "alolan" in formname: suffix = "-alola"
    elif "galarian" in formname: suffix = "-galar"
    elif "hisuian" in formname: suffix = "-hisui"
    elif "paldean" in formname: suffix = "-paldea"
    else:
        custom = sanitize(formname)
        if custom:
            suffix = f"-{custom}"

    exts = [".png", ".jpg", ".jpeg", ".gif", ".webp"]
    for ext in exts:
        if suffix:
            candidates.append(os.path.join(ASSETS_SPRITES, f"{base}{suffix}{ext}"))
        candidates.append(os.path.join(ASSETS_SPRITES, f"{base}{ext}"))

    # As a last resort, fall back to the icon path (often present locally)
    local_icon = entry.get("__icon_local")
    if local_icon and os.path.isfile(local_icon):
        candidates.append(local_icon)

    return candidates

def _load_forms_recursive(forms_dir: str) -> List[dict]:
    """Recursively load all forms from /forms/, sorting by SortIndex if present."""
    out = []
    if not os.path.isdir(forms_dir):
        return out

    for fdir in sorted(_list_dirs(forms_dir)):
        entry_path = os.path.join(fdir, "entry.json")
        data = _read_json(entry_path) if os.path.exists(entry_path) else {}
        if not data:
            print(f"[WARN] Missing/invalid form entry.json in {fdir}")
            continue
        data["Forms"] = _load_forms_recursive(os.path.join(fdir, "forms"))
        data["__path"] = entry_path
        data["__icon_local"] = _resolve_icon_for_folder(fdir)
        out.append(data)

    # ✅ Sort by SortIndex first, then alphabetically by FormName
    out.sort(key=lambda d: (d.get("SortIndex", 9999), str(d.get("FormName", "")).lower()))
    return out

def _load_all_species() -> List[dict]:
    species = []
    if not os.path.isdir(DEX_DIR):
        return species
    for spath in sorted(_list_dirs(DEX_DIR)):
        entry_path = os.path.join(spath, "entry.json")
        if not os.path.exists(entry_path):
            print(f"[WARN] No entry.json in {spath}")
            continue
        data = _read_json(entry_path)
        if not data:
            print(f"[WARN] Could not read data for {spath}")
            continue
        data["Forms"] = _load_forms_recursive(os.path.join(spath, "forms"))
        data["__path"] = entry_path
        data["__icon_local"] = _resolve_icon_for_folder(spath)
        species.append(data)
    return species


def _ensure_species_folder(dexid: str, species_name: str) -> str:
    """Return absolute folder path for species, creating it if needed.
       Official (has DexID): '####_Species', else: 'Species' only.
    """
    clean_name = re.sub(r"[^\w\-\s]", "", species_name or "").strip()
    clean_name = re.sub(r"\s+", "_", clean_name)
    if dexid and dexid.isdigit():
        folder = f"{int(dexid):04d}_{clean_name}"
    else:
        folder = clean_name or "NewSpecies"
        base = folder; n = 2
        while os.path.exists(os.path.join(DEX_DIR, folder)):
            folder = f"{base}_{n}"; n += 1
    abs_folder = os.path.join(DEX_DIR, folder)
    os.makedirs(abs_folder, exist_ok=True)
    os.makedirs(os.path.join(abs_folder, "sprites"), exist_ok=True)
    return abs_folder

def _save_entry_recursive(entry: dict, default_species: str = "") -> None:
    """Write entry.json for this node and all its forms (no numeric prefixes)."""
    # Resolve path
    path = entry.get("__path", "")
    if not path:
        # create new species or form path
        if entry.get("FormName"):
            base_dir = entry.get("__base_dir")
            forms_dir = os.path.join(base_dir, "forms")
            os.makedirs(forms_dir, exist_ok=True)

            # 🔹 derive folder name from FormName (no prefix)
            form_folder = entry.get("__folder_name")
            if not form_folder:
                slug = sanitize_filename(entry.get("FormName", "form"))
                form_folder = slug or "form"
            abs_dir = os.path.join(forms_dir, form_folder)
            os.makedirs(os.path.join(abs_dir, "images", "icon"), exist_ok=True)
            os.makedirs(os.path.join(abs_dir, "images", "sprite"), exist_ok=True)
            os.makedirs(os.path.join(abs_dir, "learnsets"), exist_ok=True)
            os.makedirs(os.path.join(abs_dir, "locations"), exist_ok=True)
            path = os.path.join(abs_dir, "entry.json")
            entry["__path"] = path
        else:
            base_dir = _ensure_species_folder(str(entry.get("DexID","") or ""), entry.get("Species",""))
            path = os.path.join(base_dir, "entry.json")
            entry["__path"] = path

    # Prepare cleaned dict (strip internal/private keys)
    to_write = {}
    for k, v in entry.items():
        if k in ("__path", "__icon_local", "__base_dir", "__folder_name", "Forms"):
            continue
        if k.startswith("_"):
            continue
        to_write[k] = v

    _write_json(path, to_write)

    # 🔹 Cascade SortIndex and save child forms
    base_dir = os.path.dirname(path)
    for idx, f in enumerate(entry.get("Forms", []) or []):
        f.setdefault("__base_dir", base_dir)
        f.setdefault("SortIndex", idx + 1)
        if "__folder_name" not in f:
            slug = sanitize_filename(f.get("FormName", "form"))
            f["__folder_name"] = slug or f"form-{idx+1}"
        _save_entry_recursive(f, default_species or entry.get("Species", ""))


# -------------------------------------------------------------
# 🪄 Reorder Forms Dialog
# -------------------------------------------------------------

class ReorderFormsDialog(QDialog):
    """Drag-and-drop list dialog for reordering form SortIndex values."""
    def __init__(self, forms: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Reorder Forms")
        self.setMinimumWidth(320)
        self.forms = forms  # live reference (will update SortIndex)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Drag the forms to reorder their appearance:"))

        self.list = QListWidget()
        self.list.setDragDropMode(QListWidget.InternalMove)
        self.list.setDefaultDropAction(Qt.MoveAction)
        self.list.setAlternatingRowColors(True)
        layout.addWidget(self.list, 1)

        # Populate list
        for f in sorted(forms, key=lambda x: x.get("SortIndex", 9999)):
            name = f.get("FormName", "(Unnamed Form)")
            item = QListWidgetItem(name)
            self.list.addItem(item)

        # OK / Cancel buttons
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def apply_new_order(self):
        """Apply the new SortIndex values back to the forms list."""
        for idx in range(self.list.count()):
            name = self.list.item(idx).text()
            for f in self.forms:
                if f.get("FormName") == name:
                    f["SortIndex"] = idx + 1
                    break

class SearchSpeciesDialog(QDialog):
    """
    Searchable species picker (base species only).
    - Shows all species.
    - Already-linked species appear greyed out and disabled.
    - User can only select new, unlinked ones.
    """
    def __init__(self, all_species: list[str], parent=None,
                 title: str = "Choose Species",
                 disabled_species: Optional[list[str]] = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(360)
        self._all = sorted(set([s for s in all_species if s]))
        self._filtered = self._all[:]
        # normalize disabled list
        self.disabled_species = set([s.strip().lower() for s in (disabled_species or [])])

        print("[DEBUG] Disabled species list:", self.disabled_species)

        lay = QVBoxLayout(self)
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Search species…")
        lay.addWidget(self.search)

        self.list = QListWidget(self)
        self.list.setSelectionMode(QListWidget.SingleSelection)
        lay.addWidget(self.list, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        lay.addWidget(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        self.search.textChanged.connect(self._on_search)
        self.list.itemDoubleClicked.connect(lambda *_: self.accept())

        # populate list initially
        self._populate_list()

    # ---------------------- internals ----------------------
    def _populate_list(self):
        """Populate the list widget with current filter, greying out disabled items."""
        self.list.clear()
        for s in self._filtered:
            item = QListWidgetItem(s)
            key = s.strip().lower()
            if key in self.disabled_species:
                print(f"[DEBUG] Disabling '{s}' (matched key '{key}')")
                # greyed out + disabled
                item.setFlags(item.flags() & ~Qt.ItemIsSelectable & ~Qt.ItemIsEnabled)
                item.setForeground(QColor("#888"))
                item.setToolTip("Already linked in this evolution chain")
            self.list.addItem(item)

    def _on_search(self, text: str):
        t = (text or "").strip().lower()
        if not t:
            self._filtered = self._all[:]
        else:
            self._filtered = [s for s in self._all if t in s.lower()]
        self._populate_list()

    def chosen(self) -> Optional[str]:
        it = self.list.currentItem()
        if not it or not it.isSelected():
            return None
        if not (it.flags() & Qt.ItemIsEnabled):
            return None
        return it.text()

class MiniEvoCanvas(QWidget):
    """Compact, clickable evolution tree for the Evolution Chain editor."""

    def __init__(self, viewer, species_name: str, parent_editor=None):
        super().__init__()
        self.viewer = viewer
        self.species_name = species_name
        self.parent_editor = parent_editor
        self.setLayout(QHBoxLayout())
        self.layout().setAlignment(Qt.AlignHCenter)
        self.layout().setSpacing(24)
        self.refresh()
        self.setMinimumHeight(110)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    # -------------------------------------------------------------

    def refresh(self):
        """Redraw the evolution chain (handles branches with fork arrows)."""
        # clear layout
        while self.layout().count():
            item = self.layout().takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        root, graph, nodes = self.viewer._family_graph_from_links(self.species_name)
        if not graph:
            msg = QLabel("(No evolution data found)")
            msg.setStyleSheet("color:#666; font-style:italic;")
            self.layout().addWidget(msg)
            return

        index = self.viewer._build_species_index()
        norm = lambda n: (n or "").strip().lower()
        current_norm = norm(self.species_name)

        from collections import deque, defaultdict
        levels = defaultdict(list)
        seen = set()
        q = deque([(norm(root), 0)])
        while q:
            node, depth = q.popleft()
            if node in seen:
                continue
            seen.add(node)
            levels[depth].append(node)
            for nxt in sorted(graph.get(node, [])):
                if nxt not in seen:
                    q.append((nxt, depth + 1))

        # --- render stage columns ---
        for depth in sorted(levels.keys()):
            # this stage’s Pokémon shown side-by-side
            stage_row = QHBoxLayout()
            stage_row.setAlignment(Qt.AlignHCenter)
            stage_row.setSpacing(20)

            for lname in levels[depth]:
                mon, canon = None, None
                for k in index.keys():
                    if norm(k) == lname:
                        mon = index[k]; canon = k; break
                if not mon:
                    continue

                is_anchor = bool(mon.get("Anchor", False))
                is_selected = norm(canon) == current_norm

                # crown
                crown_lbl = QLabel("👑" if is_anchor else "")
                crown_lbl.setAlignment(Qt.AlignCenter)
                crown_lbl.setStyleSheet("font-size:12pt; margin-bottom:0px;")

                # icon
                icon_path = self.viewer._resolve_icon_path(mon)
                pix = QPixmap(icon_path)
                if pix.isNull():
                    pix = QPixmap(32, 32)
                    pix.fill(QColor("#ccc"))
                pix = pix.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation)

                icon_lbl = QLabel()
                icon_lbl.setPixmap(pix)
                icon_lbl.setAlignment(Qt.AlignCenter)
                icon_lbl.setFixedSize(40, 40)
                icon_lbl.setCursor(Qt.PointingHandCursor)

                # highlight
                icon_lbl.setStyleSheet(
                    "border: 2px solid gold; border-radius: 6px; padding: 1px;"
                    if is_selected else
                    "border: 2px solid transparent; border-radius: 6px; padding: 1px;"
                )

                if self.parent_editor:
                    icon_lbl.mousePressEvent = lambda e, n=canon: self.parent_editor.jump_to_species(n)

                # name label
                name_lbl = QLabel(mon.get("Species", canon))
                name_lbl.setAlignment(Qt.AlignCenter)
                name_lbl.setWordWrap(True)
                name_lbl.setStyleSheet("font-size:8pt; font-weight:600; margin-top:2px;")

                # stack vertical
                cell = QWidget()
                v = QVBoxLayout(cell)
                v.setAlignment(Qt.AlignHCenter)
                v.setContentsMargins(0, 2, 0, 2)
                v.setSpacing(4)
                v.addWidget(crown_lbl)
                v.addWidget(icon_lbl)
                v.addWidget(name_lbl)
                cell.setMinimumHeight(95)
                cell.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
                stage_row.addWidget(cell)

            colw = QWidget()
            colw.setLayout(stage_row)
            self.layout().addWidget(colw)

            # --- arrow logic between columns ---
            if depth < len(levels) - 1:
                next_level = levels[depth + 1]
                branch_arrow = len(next_level) > 1  # branch indicator
                arrow = QLabel("⤳" if branch_arrow else "➜")
                arrow.setAlignment(Qt.AlignCenter)
                arrow.setStyleSheet(
                    "font-size:22px; color:#666; margin:10px 6px;"
                    if branch_arrow else
                    "font-size:20px; color:#666; margin:10px 6px;"
                )
                self.layout().addWidget(arrow)

        # safe vertical space
        self.setMinimumHeight(130)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)




class QuickEvolutionEditorDialog(QDialog):
    """
    Minimal, intuitive evolution editor for a single species context:
      - Add Prevolution (X -> current)
      - Add Evolution  (current -> X)
      - Add Form       (creates a lateral form folder under current species)
    It updates BOTH ends symmetrically in self.data (in-memory).
    """
    def __init__(self, parent_view, current_path: list[int], parent=None):
        super().__init__(parent)
        self.view = parent_view               # DexViewerFast instance
        self.path = list(current_path)        # selection path (species or form)
        self.entry = self.view.get_entry_by_path(self.path)
        self.root_species = self.view.data[self.path[0]]  # base species entry
        self.setWindowTitle(f"Edit Evolution Chain — {self.entry.get('Species','—')}")
        self.setMinimumWidth(520)

        lay = QVBoxLayout(self)

        # --- Header with icon + name (store refs so we can update on jump) ---
        hdr = QHBoxLayout()

        self.header_icon = QLabel()
        pm = self.view._pix_icon(self.root_species)
        self.header_icon.setPixmap(pm)
        self.header_icon.setFixedSize(48, 48)
        self.header_icon.setAlignment(Qt.AlignCenter)
        hdr.addWidget(self.header_icon, 0)

        title_col = QVBoxLayout()
        self.header_label = QLabel(self.root_species.get("Species", "—"))
        self.header_label.setStyleSheet("font-weight:700; font-size:14pt;")
        title_col.addWidget(self.header_label)

        self.header_sublabel = QLabel(self.entry.get("FormName", ""))
        self.header_sublabel.setStyleSheet("font-style:italic; color:#666;")
        if not self.entry.get("FormName"):
            self.header_sublabel.hide()
        title_col.addWidget(self.header_sublabel)

        hdr.addLayout(title_col, 1)
        lay.addLayout(hdr)

        # --- Mini Evolution Chart ---
        self.mini_chart = MiniEvoCanvas(self.view,
                                        self.root_species.get("Species", ""),
                                        parent_editor=self)
        self.mini_chart.setFixedHeight(160)
        lay.addWidget(self.mini_chart)

        # Buttons row
        btns = QHBoxLayout()
        self.btn_add_prev = QPushButton("Add Prevolution")
        self.btn_add_next = QPushButton("Add Evolution")
        self.btn_add_form = QPushButton("Add Form")
        self._refresh_action_buttons()
        btns.addWidget(self.btn_add_prev)
        btns.addWidget(self.btn_add_next)
        btns.addStretch(1)
        btns.addWidget(self.btn_add_form)
        lay.addLayout(btns)

        # Methods quick fields (applies to the last created/selected link)
        form = QFormLayout()
        self.method = QLineEdit(); self.method.setPlaceholderText("e.g. Friendship / UseItem / LevelUp")
        self.item   = QLineEdit(); self.item.setPlaceholderText("Item name (if any)")
        self.conds  = QLineEdit(); self.conds.setPlaceholderText("Conditions (comma-separated)")
        form.addRow("Method:", self.method)
        form.addRow("Item:", self.item)
        form.addRow("Conditions:", self.conds)
        lay.addLayout(form)

        # --- Set Anchor (applies to the whole family) ---
        anchor_row = QHBoxLayout()
        anchor_row.setSpacing(8)
        anchor_row.addWidget(QLabel("Set Anchor:"))

        self.anchor_combo = QComboBox()
        self.anchor_combo.setMinimumWidth(200)
        anchor_row.addWidget(self.anchor_combo, 1)

        # --- Revert to Auto button ---
        self.btn_revert_auto = QPushButton("↩ Revert to Auto Anchor")
        self.btn_revert_auto.setToolTip("Clear manual override and restore automatic anchor rule")
        self.btn_revert_auto.setFixedHeight(26)
        anchor_row.addWidget(self.btn_revert_auto)

        lay.addLayout(anchor_row)

        # populate + wire
        self._populate_anchor_combo()
        self.anchor_combo.currentTextChanged.connect(self._on_anchor_changed)
        self.btn_revert_auto.clicked.connect(self._on_revert_auto_anchor)

        # Footer buttons
        box = QDialogButtonBox(QDialogButtonBox.Close, self)
        lay.addWidget(box)
        box.rejected.connect(self.reject)
        box.accepted.connect(self.accept)

        # Disable when a non-evolving form is selected
        if self.entry.get("FormName") and (self.entry.get("CanEvolve") is False or
                                           (isinstance(self.entry.get("EvolutionLock"), dict) and
                                            self.entry["EvolutionLock"].get("CanEvolve") is False)):
            self.btn_add_prev.setEnabled(False)
            self.btn_add_next.setEnabled(False)

        # Wire actions
        self.btn_add_prev.clicked.connect(self._add_prevo)
        self.btn_add_next.clicked.connect(self._add_evo)
        self.btn_add_form.clicked.connect(self._add_form)

    # ---------- helpers ----------
    def _species_names(self) -> list[str]:
        return [sp.get("Species") for sp in self.view.data if sp.get("Species")]

    def _find_species_entry(self, name: str) -> Optional[dict]:
        for sp in self.view.data:
            if sp.get("Species","") == name:
                return sp
        return None

    def _append_evo(self, src: dict, dst_name: str, method: str, item: str, conds: list[str]):
        evos = src.setdefault("Evolutions", [])
        # If already present, just update the method/item/conds
        for e in evos:
            if e.get("To") == dst_name:
                e["Method"] = method; e["Item"] = item; e["Conditions"] = conds
                return
        evos.append({"To": dst_name, "Method": method, "Item": item, "Conditions": conds})

    def _set_prevo(self, node: dict, parent_name: str, method: str, item: str, conds: list[str]):
        node["EvolvesFrom"] = {"Species": parent_name, "Method": method, "Item": item, "Conditions": conds}

    def _collect_chain_members(self, species_name: str):
        """
        Return all species connected via the same bidirectional evolution graph
        used by the Evolution Chart.
        """
        norm = lambda s: (s or "").strip().lower()
        seen = set()
        queue = [norm(species_name)]

        # Rebuild a bidirectional adjacency graph from the chart’s own logic
        graph = {}
        # pull directly from the viewer’s chart source rather than raw links
        for src, vlist in (self.view.evolution_links or {}).items():
            s = norm(src)
            for entry in vlist:
                # accept dict or string
                if isinstance(entry, dict):
                    t = norm(entry.get("To"))
                elif isinstance(entry, str):
                    t = norm(entry)
                else:
                    continue
                if not t:
                    continue
                graph.setdefault(s, set()).add(t)
                graph.setdefault(t, set()).add(s)

        # also include reverse edges discovered in populate_evo_chart’s graph
        try:
            root, chart_graph, nodes = self.view._family_graph_from_links(species_name, include_noncanon=True)
            for a, targets in chart_graph.items():
                a_norm = norm(a)
                for b in targets:
                    b_norm = norm(b)
                    graph.setdefault(a_norm, set()).add(b_norm)
                    graph.setdefault(b_norm, set()).add(a_norm)
        except Exception as e:
            print("[WARN] Could not read family graph:", e)

        # crawl through the merged graph
        while queue:
            cur = queue.pop()
            if cur in seen:
                continue
            seen.add(cur)
            for nxt in graph.get(cur, []):
                if nxt not in seen:
                    queue.append(nxt)

        print(f"[DEBUG] Family for {species_name}: {seen}")
        return seen
    
    def _get_index(self) -> dict:
        """Case-sensitive index: Species -> entry (base species only)."""
        return self.view._build_species_index()

    def _entry_for_species(self, species_name: str) -> Optional[dict]:
        idx = self._get_index()
        # resolve case-insensitively to canonical key
        key = None
        low = species_name.strip().lower()
        for k in idx.keys():
            if k.strip().lower() == low:
                key = k; break
        return idx.get(key) if key else None

    def _current_family_names(self) -> list[str]:
        """Return family members as nicely cased names, using index."""
        cur_name = self.root_species.get("Species", "")
        norms = self._collect_chain_members(cur_name)
        out = []
        idx = self._get_index()
        for k in idx.keys():
            if k.strip().lower() in norms:
                out.append(k)
        # Make sure current species is present even if not in links
        if cur_name and cur_name not in out:
            out.append(cur_name)
        return sorted(out)

    def _find_current_anchor_name(self) -> Optional[str]:
        """Return the species name that currently has Anchor=True within this family."""
        for name in self._current_family_names():
            ent = self._entry_for_species(name)
            if ent and ent.get("Anchor", False):
                return name
        return None
    
    def _auto_determine_anchor(self) -> Optional[str]:
        """
        Determine automatic anchor unless a manual anchor exists.
        """
        # --- respect manual override ---
        manual_anchor = None
        for name in self._current_family_names():
            entry = self._entry_for_species(name)
            if entry and entry.get("AnchorManual", False):
                manual_anchor = name
                break
        if manual_anchor:
            print(f"[DEBUG] Manual anchor present, skipping auto calculation: {manual_anchor}")
            return manual_anchor
    
        family_names = self._current_family_names()
        if not family_names:
            return None

        index = self._get_index()
        norm = lambda s: (s or "").strip().lower()

        # Gather info for each species in family
        candidates = []
        for name in family_names:
            entry = index.get(name)
            if not entry:
                continue
            root_distance = 0
            # Crawl upwards to count how deep it is
            cur = entry
            while isinstance(cur.get("EvolvesFrom"), dict):
                parent = cur["EvolvesFrom"].get("Species")
                if not parent:
                    break
                root_distance += 1
                cur = index.get(parent)
                if not cur:
                    break
            gen = entry.get("Generation", 99)
            dexid = 9999
            try:
                dexid = int(entry.get("DexID", "9999").strip("#"))
            except Exception:
                pass
            candidates.append((root_distance, gen, dexid, name))

        # Sort: root_distance asc, gen asc, dexid asc
        candidates.sort(key=lambda x: (x[0], x[1], x[2]))

        chosen = candidates[0][3] if candidates else None
        print(f"[DEBUG] Auto-determined anchor for family {family_names}: {chosen}")
        return chosen

    def _infer_default_anchor_name(self) -> str:
        """Fallback if no Anchor flag found — uses auto-anchor rule."""
        auto = self._auto_determine_anchor()
        if auto:
            return auto
        cur = self.root_species.get("Species", "")
        fam = self._current_family_names()
        if cur in fam:
            return cur
        return fam[0] if fam else cur

    def _populate_anchor_combo(self):
        """Fill the combo with the current family and select the current/anchored one."""
        names = self._current_family_names()
        self.anchor_combo.blockSignals(True)
        self.anchor_combo.clear()
        if not names:
            self.anchor_combo.addItem("(No family found)")
            self.anchor_combo.setEnabled(False)
            self.anchor_combo.blockSignals(False)
            return

        self.anchor_combo.addItems(names)
        self.anchor_combo.setEnabled(True)

        # pick current anchor (or fallback)
        current = self._find_current_anchor_name() or self._infer_default_anchor_name()
        i = self.anchor_combo.findText(current)
        if i >= 0:
            self.anchor_combo.setCurrentIndex(i)
        self.anchor_combo.blockSignals(False)

    def _apply_anchor(self, anchor_name: str, manual: bool = False):
        """
        Set Anchor=True on one species in family, False on the rest.
        If manual=True, also mark this species as a manual override.
        """
        fam = self._current_family_names()
        for name in fam:
            ent = self._entry_for_species(name)
            if not ent:
                continue
            is_anchor = (name == anchor_name)
            ent["Anchor"] = is_anchor
            # clear manual flag for non-anchors
            if is_anchor:
                ent["AnchorManual"] = manual
            else:
                ent.pop("AnchorManual", None)

        self.mini_chart.refresh()
        self.view.unsaved_changes = self.view._check_if_dirty()
        self.view._update_window_title()

    def _on_anchor_changed(self, name: str):
        """User selected a different anchor manually."""
        if not name or name.startswith("("):
            return
        print(f"[DEBUG] Manual anchor set to {name}")
        self._apply_anchor(name, manual=True)

    def _on_revert_auto_anchor(self):
        """User clicked 'Revert to Auto Anchor'."""
        fam = self._current_family_names()
        # clear manual flags
        for name in fam:
            ent = self._entry_for_species(name)
            if ent:
                ent.pop("AnchorManual", None)

        # re-run auto rule
        new_anchor = self._auto_determine_anchor()
        if new_anchor:
            self._apply_anchor(new_anchor, manual=False)
            print(f"[DEBUG] Reverted to automatic anchor: {new_anchor}")
            # refresh combo quietly
            self._populate_anchor_combo()
        else:
            print("[WARN] Could not determine an automatic anchor for this family.")


    def _add_prevo(self):
        """Add a prevolution (X → current) and auto-recalculate family anchor."""
        cur_name = self.root_species.get("Species", "")
        family = self._collect_chain_members(cur_name)
        excluded = [s for s in family] + [cur_name.strip().lower()]

        dlg = SearchSpeciesDialog(
            self._species_names(), self, "Choose Prevolution", disabled_species=excluded
        )
        if dlg.exec() != QDialog.Accepted:
            return

        prev_name = dlg.chosen()
        if not prev_name or prev_name.strip().lower() == cur_name.strip().lower():
            return

        method = self.method.text().strip()
        item   = self.item.text().strip()
        conds  = [c.strip() for c in self.conds.text().split(",") if c.strip()]

        prev = self._find_species_entry(prev_name)
        cur  = self.root_species

        # current evolves from prev; prev evolves to current
        self._set_prevo(cur, prev_name, method, item, conds)
        self._append_evo(prev, cur_name, method, item, conds)

        # --- auto-anchor recalculation ---
        new_anchor = self._auto_determine_anchor()
        if new_anchor:
            self._apply_anchor(new_anchor)
            print(f"[DEBUG] Auto-anchor updated after linking prevo: {new_anchor}")

        QMessageBox.information(self, "Linked", f"{prev_name} ➜ {cur_name} linked.")
        self.view.unsaved_changes = self.view._check_if_dirty()
        self.view._update_window_title()
        self.view.populate_evo_chart(cur.get("__path", ""))
        self.mini_chart.refresh()
        self._refresh_action_buttons()



    def _add_evo(self):
        """Add an evolution (current → X) and auto-recalculate family anchor."""
        cur_name = self.root_species.get("Species", "")
        family = self._collect_chain_members(cur_name)
        excluded = [s for s in family] + [cur_name.strip().lower()]

        dlg = SearchSpeciesDialog(
            self._species_names(), self, "Choose Evolution", disabled_species=excluded
        )
        if dlg.exec() != QDialog.Accepted:
            return

        evo_name = dlg.chosen()
        if not evo_name or evo_name.strip().lower() == cur_name.strip().lower():
            return

        method = self.method.text().strip()
        item   = self.item.text().strip()
        conds  = [c.strip() for c in self.conds.text().split(",") if c.strip()]

        nxt = self._find_species_entry(evo_name)
        cur = self.root_species

        # current evolves to nxt; nxt evolves from current
        self._append_evo(cur, evo_name, method, item, conds)
        self._set_prevo(nxt, cur_name, method, item, conds)

        # --- auto-anchor recalculation ---
        new_anchor = self._auto_determine_anchor()
        if new_anchor:
            self._apply_anchor(new_anchor)
            print(f"[DEBUG] Auto-anchor updated after linking evo: {new_anchor}")

        QMessageBox.information(self, "Linked", f"{cur_name} ➜ {evo_name} linked.")
        self.view.unsaved_changes = self.view._check_if_dirty()
        self.view._update_window_title()
        self.view.populate_evo_chart(cur.get("__path", ""))
        self.mini_chart.refresh()
        self._refresh_action_buttons()

    def _add_form(self):
        """
        Creates a blank form folder under the current species with a type hint.
        This is a convenience for things like 'Mega Raichu X' (temporary).
        """
        cur = self.root_species
        base_dir = os.path.dirname(cur.get("__path",""))
        forms_dir = os.path.join(base_dir, "forms")
        os.makedirs(forms_dir, exist_ok=True)

        # lightweight prompt
        name, ok = QInputDialog.getText(self, "Add Form", "Form name (e.g., Mega Raichu X):")
        if not ok or not (name or "").strip():
            return
        formtype, ok2 = QInputDialog.getItem(self, "Form Type", "Type:",
                                             ["Temporary Transformation", "Unchangeable", "Conditional"], 0, False)
        if not ok2:
            return

        slug = sanitize_filename(name)
        abs_dir = os.path.join(forms_dir, slug or "form")
        for sf in [
            os.path.join(abs_dir, "images", "icon"),
            os.path.join(abs_dir, "images", "sprite"),
            os.path.join(abs_dir, "learnsets"),
            os.path.join(abs_dir, "locations")
        ]:
            os.makedirs(sf, exist_ok=True)

        new_form = {
            "FormName": name,
            "SortIndex": (max([f.get("SortIndex",0) for f in cur.get("Forms",[])] + [0]) + 1),
            "Typing": cur.get("Typing", []),
            "Region": cur.get("Region", "Unknown Regions"),
            "BaseStats": deepcopy(cur.get("BaseStats", {})),
            "Abilities": deepcopy(cur.get("Abilities", [])),
            "HiddenAbilities": deepcopy(cur.get("HiddenAbilities", [])),
            "Tags": [],
            "Notes": "",
            "Sprite": "",
            "Forms": [],
            # soft hint for later (not used by chart)
            "FormType": formtype
        }
        entry_path = os.path.join(abs_dir, "entry.json")
        _write_json(entry_path, new_form)
        new_form["__path"] = entry_path
        new_form["__icon_local"] = _resolve_icon_for_folder(abs_dir)

        cur.setdefault("Forms", []).append(new_form)
        QMessageBox.information(self, "Form Created", f"Form “{name}” added under {cur.get('Species','')}.")
        self.view.refresh_tree()
        self.view.unsaved_changes = self.view._check_if_dirty()
        self.view._update_window_title()

    def _determine_stage(self, species_name: str) -> int:
        """
        Determine the stage (1–3) of a species within its current family.

        Primary source: evolutions.json (graph distance from family root).
        Fallback: per-entry EvolvesFrom/Evolutions on the base species entry.
        """
        norm = lambda s: (s or "").strip().lower()

        # --- Try evolutions.json first ---
        try:
            root, graph, _nodes = self.view._family_graph_from_links(species_name, include_noncanon=True)
            if root and graph:
                # BFS to get distance from root
                from collections import deque
                dist = { }
                q = deque([norm(root)])
                dist[norm(root)] = 0
                while q:
                    u = q.popleft()
                    for v in graph.get(u, []):
                        if v not in dist:
                            dist[v] = dist[u] + 1
                            q.append(v)
                d = dist.get(norm(species_name))
                if d is not None:
                    return 3 if d >= 2 else (2 if d == 1 else 1)
        except Exception as e:
            print("[WARN] Stage graph fallback:", e)

        # --- Fallback: per-entry links (base entry via index) ---
        idx = self._get_index()
        entry = None
        for k, v in idx.items():
            if norm(k) == norm(species_name):
                entry = v
                break
        if not entry:
            return 1

        has_prevo = False
        ef = entry.get("EvolvesFrom")
        if isinstance(ef, dict) and ef.get("Species"):
            has_prevo = True

        evos = entry.get("Evolutions") or []
        has_evos = len(evos) > 0

        if not has_prevo:
            # If no prevo but there ARE evos, treat as Stage 1; if truly standalone, Stage 1 too
            return 1
        if has_prevo and has_evos:
            return 2
        if has_prevo and not has_evos:
            return 3
        return 1


    def _refresh_action_buttons(self):
        """
        Enable/disable 'Add Evolution' and 'Add Prevolution' based on stage rules:
        • Stage 1  -> no Prevo, Evo allowed
        • Stage 2  -> no Prevo, Evo allowed (branch possible)
        • Stage 3  -> neither allowed
        Standalone (no links at all) -> allow both.
        """
        name = self.root_species.get("Species", "")
        stage = self._determine_stage(name)
        print(f"[DEBUG] Stage for {name or '?'}: {stage}")

        # Default disable then enable per rules to avoid stale states.
        self.btn_add_prev.setEnabled(False)
        self.btn_add_next.setEnabled(False)

        # Is it standalone (no links anywhere)?
        fam = list(self._current_family_names())
        standalone = (len(fam) == 1)  # only itself

        if standalone:
            # No known links: allow both
            self.btn_add_prev.setEnabled(True)
            self.btn_add_next.setEnabled(True)
            return

        if stage == 1:
            # Base (can branch forward, cannot have prevo)
            self.btn_add_prev.setEnabled(False)
            self.btn_add_next.setEnabled(True)
        elif stage == 2:
            # Middle (can still branch forward, cannot add second prevo)
            self.btn_add_prev.setEnabled(False)
            self.btn_add_next.setEnabled(True)
        else:
            # Stage 3 (final)
            self.btn_add_prev.setEnabled(False)
            self.btn_add_next.setEnabled(False)


    def jump_to_species(self, name: str):
        """Switch the dialog context to a different species in the same family."""
        entry = self._entry_for_species(name)
        if not entry:
            print(f"[WARN] Could not jump to {name} — not found in memory.")
            return

        print(f"[DEBUG] Jumping to species: {name}")
        self.root_species = entry  # <- update context first

        # --- Update window title ---
        self.setWindowTitle(f"Edit Evolution Chain — {name}")

        # --- Update header widgets ---
        if hasattr(self, "header_label"):
            self.header_label.setText(name)

        if hasattr(self, "header_icon"):
            pm = self.view._pix_icon(entry)
            self.header_icon.setPixmap(pm)

        if hasattr(self, "header_sublabel"):
            sub = entry.get("FormName", "")
            if sub:
                self.header_sublabel.setText(sub)
                self.header_sublabel.show()
            else:
                self.header_sublabel.hide()

        # --- Refresh visuals and controls ---
        self.mini_chart.species_name = name
        self.mini_chart.refresh()
        self._populate_anchor_combo()
        self._refresh_action_buttons()



class EvolutionEditorDialog(QDialog):
    """Pop-out editor for managing EvolvesFrom / Evolutions links."""
    def __init__(self, species_name: str, all_species: list[str], entry: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Edit Evolution Chain — {species_name}")
        self.setMinimumWidth(420)
        self.entry = entry
        self.all_species = all_species
        self.species_name = species_name

        layout = QVBoxLayout(self)

        # --- Evolves From section ---
        layout.addWidget(QLabel("Evolves From:"))
        self.from_species = QComboBox()
        self.from_species.addItem("(None)")
        self.from_species.addItems(sorted(all_species))
        evo_from = entry.get("EvolvesFrom", {}).get("Species")
        if evo_from:
            idx = self.from_species.findText(evo_from)
            if idx >= 0: self.from_species.setCurrentIndex(idx + 1)
        layout.addWidget(self.from_species)

        # --- Evolutions list ---
        layout.addWidget(QLabel("Evolves To:"))
        self.list = QListWidget()
        for evo in entry.get("Evolutions", []):
            item = QListWidgetItem(evo.get("To", "(unknown)"))
            item.setData(Qt.UserRole, evo)
            self.list.addItem(item)
        layout.addWidget(self.list)

        # --- Buttons for list ---
        btn_row = QHBoxLayout()
        add_btn = QPushButton("Add")
        rem_btn = QPushButton("Remove")
        add_btn.clicked.connect(self.add_evolution)
        rem_btn.clicked.connect(self.remove_evolution)
        btn_row.addWidget(add_btn)
        btn_row.addWidget(rem_btn)
        layout.addLayout(btn_row)

        # --- Method fields ---
        self.method_field = QLineEdit(); self.method_field.setPlaceholderText("e.g., UseItem / Level / Friendship")
        self.item_field = QLineEdit(); self.item_field.setPlaceholderText("Item name or detail")
        self.cond_field = QLineEdit(); self.cond_field.setPlaceholderText("Optional conditions (comma-separated)")
        form = QFormLayout()
        form.addRow("Method:", self.method_field)
        form.addRow("Item:", self.item_field)
        form.addRow("Conditions:", self.cond_field)
        layout.addLayout(form)

        # --- Save / Cancel ---
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        # --- Signals ---
        self.list.currentItemChanged.connect(self.load_selected)

    # ---------------------- internal helpers ----------------------
    def load_selected(self, cur, _prev):
        if not cur: return
        evo = cur.data(Qt.UserRole) or {}
        self.method_field.setText(evo.get("Method", ""))
        self.item_field.setText(evo.get("Item", ""))
        self.cond_field.setText(", ".join(evo.get("Conditions", [])))

    def add_evolution(self):
        choices = [s for s in self.all_species if s != self.species_name]
        if not choices: return
        new = {"To": choices[0], "Method": "", "Item": "", "Conditions": []}
        item = QListWidgetItem(new["To"]); item.setData(Qt.UserRole, new)
        self.list.addItem(item); self.list.setCurrentItem(item)

    def remove_evolution(self):
        row = self.list.currentRow()
        if row >= 0: self.list.takeItem(row)

    def apply_changes(self):
        """Write back to entry dict."""
        # Evolves From
        val = self.from_species.currentText()
        if val == "(None)":
            self.entry["EvolvesFrom"] = {}
        else:
            self.entry["EvolvesFrom"] = {"Species": val, "Method": ""}

        # Evolutions
        evos = []
        for i in range(self.list.count()):
            item = self.list.item(i)
            evo = item.data(Qt.UserRole) or {}
            evo["To"] = item.text()
            evo["Method"] = self.method_field.text().strip()
            evo["Item"] = self.item_field.text().strip()
            evo["Conditions"] = [c.strip() for c in self.cond_field.text().split(",") if c.strip()]
            evos.append(evo)
        self.entry["Evolutions"] = evos

# -------------------- UI (unchanged layout/behavior) --------------------
class DexViewerFast(QWidget):
    def __init__(self):
        super().__init__()

        # ---- Caches ----
        self._exists_cache = {}
        self._pix_cache: dict[Tuple[str, int, int], QPixmap] = {}
        self.current_entry_path = None
        self.unsaved_changes = False
        self._saved_state = None
        self._last_saved_snapshot = None
        self._last_loaded_path = None

        #self.setWindowTitle("Pokedex App Beta 1.5")
        self.resize(1100, 720)
        ensure_dirs()

        self.data = []                 # full data (list of species)
        self.selected_path: List[int] = []  # indices path to selected node
        self.filters_active = False
        self.search_text = ""
        self.evolution_links = self._load_evolution_data()

        root_layout = QVBoxLayout(self)

        # ---------- Filters + Search ----------
        filter_row = QHBoxLayout()
        self.filter_tag = QComboBox(); self.filter_tag.addItems(["All"] + TAG_CHOICES)
        self.filter_region = QComboBox(); self.filter_region.addItems(["All"] + REGIONS)
        self.search_bar = QLineEdit(); self.search_bar.setPlaceholderText("Search Pokémon or Form...")

        filter_row.addWidget(QLabel("Filter by Tag:")); filter_row.addWidget(self.filter_tag)
        filter_row.addSpacing(12)
        filter_row.addWidget(QLabel("Filter by Region:")); filter_row.addWidget(self.filter_region)
        filter_row.addSpacing(12)
        filter_row.addWidget(QLabel("Search:")); filter_row.addWidget(self.search_bar, 1)
        filter_row.addStretch(1)
        root_layout.addLayout(filter_row)

        self.filter_tag.currentIndexChanged.connect(self.refresh_tree)
        self.filter_region.currentIndexChanged.connect(self.refresh_tree)
        self.search_bar.textChanged.connect(self.on_search_changed)

        # ---------- Splitter ----------
        splitter = QSplitter(Qt.Horizontal)
        root_layout.addWidget(splitter, 1)

        # ---------- Left Tree ----------
        left_box = QVBoxLayout()
        left_wrap = QWidget(); left_wrap.setLayout(left_box)
        splitter.addWidget(left_wrap)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setFont(QFont("Segoe UI", 10))
        left_box.addWidget(self.tree, 1)
        self.tree.itemSelectionChanged.connect(self.load_selected)

        row = QHBoxLayout()
        self.expand_all_btn = QPushButton("Expand All")
        self.collapse_all_btn = QPushButton("Collapse All")
        self.expand_all_btn.clicked.connect(self.tree.expandAll)
        self.collapse_all_btn.clicked.connect(self.tree.collapseAll)
        row.addWidget(self.expand_all_btn); row.addWidget(self.collapse_all_btn)
        left_box.addLayout(row)

        # ---------- Right Details Panel with Tabs ----------
        right = QWidget()
        splitter.addWidget(right)
        right_layout = QVBoxLayout(right)

        from PySide6.QtWidgets import QTabWidget
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabPosition(QTabWidget.North)
        self.tabs.setMovable(False)
        right_layout.addWidget(self.tabs, 1)

        # -------------------- Summary Tab --------------------
        summary_tab = QWidget()
        summary_layout = QVBoxLayout(summary_tab)
        self.tabs.addTab(summary_tab, "Summary")

        # -------------------- Evolution Chart Tab --------------------
        evo_tab = QWidget()
        evo_layout = QVBoxLayout(evo_tab)
        self.tabs.addTab(evo_tab, "Evolution Chart")

        # Canon toggle
        self.evo_toggle = QCheckBox("Show non-canon Pokémon")
        self.evo_toggle.setChecked(True)
        self.evo_toggle.stateChanged.connect(lambda: (
            self.populate_evo_chart(self.current_entry_path),
            self.refresh_tree()
        ))
        evo_layout.addWidget(self.evo_toggle, alignment=Qt.AlignRight)

        # Scrollable chart container
        from PySide6.QtWidgets import QScrollArea
        self.evo_scroll = QScrollArea()
        self.evo_scroll.setWidgetResizable(True)
        evo_layout.addWidget(self.evo_scroll, 1)

        # Title + Sprite row
        title_sprite_row = QHBoxLayout(); summary_layout.addLayout(title_sprite_row)

        # Title/Form area
        title_col = QVBoxLayout(); title_sprite_row.addLayout(title_col, 1)
        self.header_name = QLabel("—"); self.header_name.setStyleSheet("font-weight:700; font-size:22px;")
        title_col.addWidget(self.header_name)
        self.header_dex = QLabel(""); self.header_dex.setStyleSheet("color:#666;")
        title_col.addWidget(self.header_dex)

        # Sprite preview
        sprite_col = QVBoxLayout(); title_sprite_row.addLayout(sprite_col, 0)
        self.sprite_label = QLabel(); self.sprite_label.setFixedSize(QSize(128, 128))
        self.sprite_label.setFrameShape(QFrame.Box); self.sprite_label.setAlignment(Qt.AlignCenter)
        self.sprite_label.setStyleSheet("background:#eee;")
        sprite_col.addWidget(self.sprite_label, 0, Qt.AlignTop)

        sprite_btns = QHBoxLayout()
        self.load_sprite_btn = QPushButton("Load Sprite…"); sprite_btns.addWidget(self.load_sprite_btn)
        self.load_icon_btn = QPushButton("Load Icon…");   sprite_btns.addWidget(self.load_icon_btn)
        sprite_col.addLayout(sprite_btns)
        self.load_sprite_btn.clicked.connect(self.pick_sprite_for_current)
        self.load_icon_btn.clicked.connect(self.pick_icon_for_current)

        # --- Details form inside Summary tab ---
        form = QFormLayout(); summary_layout.addLayout(form)
        self.dexid_edit = QLineEdit()
        self.species_edit = QLineEdit()
        self.formname_edit = QLineEdit()
        form.addRow("DexID:", self.dexid_edit)
        form.addRow("Species:", self.species_edit)
        form.addRow("Form Name:", self.formname_edit)

        region_row = QHBoxLayout()
        self.region_combo = QComboBox(); self.region_combo.addItems(REGIONS)
        region_row.addWidget(self.region_combo); region_row.addStretch(1)
        form.addRow("Region:", region_row)

        # --- Tags + Open Folder button ---
        self.tags_edit = QLineEdit()
        self.tags_edit.setPlaceholderText("Comma-separated (e.g., Mega, Regional Form)")

        self.btn_open_folder = QPushButton("📂 Open Folder")
        self.btn_open_folder.setFixedHeight(22)
        self.btn_open_folder.clicked.connect(self.open_entry_folder)

        tags_row = QWidget()
        tags_layout = QHBoxLayout(tags_row)
        tags_layout.setContentsMargins(0, 0, 0, 0)
        tags_layout.addWidget(self.tags_edit, 1)
        tags_layout.addWidget(self.btn_open_folder, 0)

        form.addRow("Tags:", tags_row)

        self.typing_edit = QLineEdit(); self.typing_edit.setPlaceholderText("e.g., Grass, Poison")
        form.addRow("Typing:", self.typing_edit)

        # --- Canon checkbox ---
        self.canon_check = QCheckBox("Canon Pokémon")
        self.canon_check.setChecked(True)
        form.addRow("Canon:", self.canon_check)
        self.canon_check.stateChanged.connect(self._on_field_edited)

        stats_row = QHBoxLayout()
        self.hp = QSpinBox(); self.hp.setRange(0, 255); self.hp.setPrefix("HP ")
        self.atk = QSpinBox(); self.atk.setRange(0, 255); self.atk.setPrefix("Atk ")
        self.def_ = QSpinBox(); self.def_.setRange(0, 255); self.def_.setPrefix("Def ")
        self.spa = QSpinBox(); self.spa.setRange(0, 255); self.spa.setPrefix("SpA ")
        self.spd = QSpinBox(); self.spd.setRange(0, 255); self.spd.setPrefix("SpD ")
        self.spe = QSpinBox(); self.spe.setRange(0, 255); self.spe.setPrefix("Spe ")
        for w in (self.hp, self.atk, self.def_, self.spa, self.spd, self.spe):
            w.setFixedWidth(90); stats_row.addWidget(w)
        stats_row.addStretch(1)
        form.addRow("Base Stats:", stats_row)

        # -------------------- Learnset Tab --------------------
        learn_tab = QWidget(); learn_layout = QVBoxLayout(learn_tab)
        learn_layout.addWidget(QLabel("Learnset data will appear here."))
        self.tabs.addTab(learn_tab, "Learnset")

        # -------------------- Locations Tab --------------------
        loc_tab = QWidget(); loc_layout = QVBoxLayout(loc_tab)
        loc_layout.addWidget(QLabel("Encounter location data will appear here."))
        self.tabs.addTab(loc_tab, "Locations")

        # -------------------- Living Dex Tab --------------------
        living_tab = QWidget(); living_layout = QVBoxLayout(living_tab)
        living_layout.addWidget(QLabel("Living Dex tracking will appear here."))
        self.tabs.addTab(living_tab, "Living Dex")

        # ---- Persistent Family Tree section ----
        self.family_frame = QFrame()
        self.family_frame.setFrameShape(QFrame.StyledPanel)
        self.family_frame.setStyleSheet("background:#f6f6f6; border:none;")
        family_layout = QVBoxLayout(self.family_frame)
        family_layout.setContentsMargins(8, 4, 8, 4)

        family_title = QLabel("Forms")
        family_title.setObjectName("family_title")
        family_title.setAlignment(Qt.AlignHCenter)
        family_title.setStyleSheet("font-weight:600; color:#444; margin:4px 0; text-align:center;")
        family_layout.addWidget(family_title, alignment=Qt.AlignHCenter)

        self.family_row = QHBoxLayout()
        self.family_row.setSpacing(12)
        self.family_row.setAlignment(Qt.AlignHCenter)
        family_layout.addLayout(self.family_row)

        right_layout.addWidget(self.family_frame)

        # ---- Persistent section below tabs ----
        self.notes = QTextEdit()
        self.notes.setPlaceholderText("Notes / Family Info")
        self.notes.setFixedHeight(120)
        right_layout.addWidget(self.notes)

        self.edit_hint = QLabel("")
        self.edit_hint.setStyleSheet("color:#666;")
        right_layout.addWidget(self.edit_hint)



        # ---------- Bottom Buttons ----------
        buttons = QHBoxLayout(); root_layout.addLayout(buttons)
        self.add_species_btn = QPushButton("Add Species")
        self.add_form_btn = QPushButton("Add Form")
        self.delete_btn = QPushButton("Delete")
        self.save_btn = QPushButton("Save")
        self.reload_btn = QPushButton("Reload")
        for b in (self.add_species_btn, self.add_form_btn, self.delete_btn, self.save_btn, self.reload_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)

        self.reorder_forms_btn = QPushButton("Reorder Forms…")
        buttons.addWidget(self.reorder_forms_btn)
        self.reorder_forms_btn.clicked.connect(self.reorder_forms)

        self.edit_evo_btn = QPushButton("Edit Evolution Chain…")
        buttons.addWidget(self.edit_evo_btn)
        self.edit_evo_btn.clicked.connect(self.edit_evolution_chain)

        self.add_species_btn.clicked.connect(self.add_species)
        self.add_form_btn.clicked.connect(self.add_form)
        self.delete_btn.clicked.connect(self.delete_entry)
        self.save_btn.clicked.connect(self.save_changes)
        self.reload_btn.clicked.connect(self.load_file)

        # --- Track field edits (mark unsaved changes) ---
        self.species_edit.textChanged.connect(self._on_field_edited)
        self.formname_edit.textChanged.connect(self._on_field_edited)
        self.region_combo.currentIndexChanged.connect(self._on_field_edited)
        self.tags_edit.textChanged.connect(self._on_field_edited)
        self.typing_edit.textChanged.connect(self._on_field_edited)
        self.notes.textChanged.connect(self._on_field_edited)
        for spin in (self.hp, self.atk, self.def_, self.spa, self.spd, self.spe):
            spin.valueChanged.connect(self._on_field_edited)
        
        # Load data
        self._update_window_title()
        self.load_file()

    # ---------------------- Small utils ----------------------
    def _exists(self, path: str) -> bool:
        if path in self._exists_cache:
            return self._exists_cache[path]
        ok = os.path.exists(path)
        self._exists_cache[path] = ok
        return ok

    def _pix(self, path: str, w: int, h: int) -> Optional[QPixmap]:
        pm = QPixmap(path)
        if pm.isNull():
            return None
        if pm.width() > w or pm.height() > h:
            pm = pm.scaled(w, h, Qt.KeepAspectRatio, Qt.FastTransformation)
        return pm

    def style_form_label(self, label: QLabel, name: str):
        font = label.font(); font.setItalic(True); label.setFont(font)
        color = "black"; name_lower = (name or "").lower()
        if "mega" in name_lower: color = "#0E4700"
        elif "gigantamax" in name_lower or "gmax" in name_lower: color = "#5A025A"
        elif "alolan" in name_lower: color = "#E97C00"
        elif "galarian" in name_lower: color = "#A93BBE"
        elif "hisuian" in name_lower: color = "#0CBAC0"
        elif "paldean" in name_lower: color = "#5F0202"
        label.setStyleSheet(f"color: {color}; font-style: italic;")

    # ---------------------- File / Tree ----------------------
    def on_search_changed(self, text):
        self.search_text = text.strip().lower()
        self.refresh_tree()

    def load_file(self):
        """Load from modular folder structure under ./dex/ (no nudex.json)."""
        try:
            if not os.path.isdir(DEX_DIR):
                raise FileNotFoundError(f"Missing folder: {DEX_DIR}")
            self.data = _load_all_species()
        except Exception as e:
            QMessageBox.critical(self, "Load Error", f"Failed to read modular data:\n{e}")
            self.data = []
            return
        self._pix_cache.clear()
        self._exists_cache.clear()
        self.refresh_tree()
        self._saved_state = deepcopy(self.data)
        self.unsaved_changes = False
        self._update_window_title()

    def _resolve_icon_path(self, mon: dict) -> str:
        """Original icon resolver, now preferring local images/icon/ first."""
        # ⭐ Prefer local modular icon if present
        local_icon = _find_local_icon(mon)
        if local_icon and os.path.isfile(local_icon):
            return local_icon

        # 1️⃣ Manual override (relative to ROOT_DIR or absolute)
        manual_icon = mon.get("Icon", "")
        if manual_icon:
            candidate = manual_icon if os.path.isabs(manual_icon) else os.path.join(ROOT_DIR, manual_icon)
            if self._exists(candidate):
                return candidate

        # 2️⃣ Automatic fallback by (Species, FormName) using assets/icons like original
        def sanitize(name: str) -> str:
            base = (name or "").strip().lower()
            base = base.replace("♀", "f").replace("♂", "m")
            base = base.replace("’", "").replace("'", "")
            base = re.sub(r"[^\w\-\s\.]", "", base, flags=re.UNICODE)
            base = re.sub(r"\s+", "_", base)
            return base

        species_name = sanitize(mon.get("Species", ""))
        form_name = (mon.get("FormName", "") or "").lower()

        suffix = ""
        if "mega " in form_name:
            if "mega x" in form_name: suffix = "-mega-x"
            elif "mega y" in form_name: suffix = "-mega-y"
            else: suffix = "-mega"
        elif "gigantamax" in form_name or "gmax" in form_name:
            suffix = "-gmax"
        elif "alolan" in form_name: suffix = "-alola"
        elif "galarian" in form_name: suffix = "-galar"
        elif "hisuian" in form_name: suffix = "-hisui"
        elif "paldean" in form_name: suffix = "-paldea"
        else:
            custom = sanitize(form_name)
            if custom:
                suffix = f"-{custom}"

        base_icon = os.path.join(ASSETS_ICONS, f"{species_name}.png")
        variant_icon = os.path.join(ASSETS_ICONS, f"{species_name}{suffix}.png") if suffix else None

        if variant_icon and self._exists(variant_icon):
            return variant_icon
        if self._exists(base_icon):
            return base_icon

        fallback = os.path.join(ASSETS_DIR, "000.png")
        return fallback if self._exists(fallback) else base_icon

    def _resolve_sprite_candidates(self, entry: dict, fallback_species: str = "") -> list[str]:
        """Resolve sprite candidates, preferring local modular images first."""
        candidates: list[str] = []

        # ⭐ ALWAYS check for local modular sprite first
        local_sprite = _find_local_sprite(entry)
        if local_sprite and os.path.isfile(local_sprite):
            candidates.append(local_sprite)

        # 1️⃣ Manual override (explicit Sprite path)
        spr = entry.get("Sprite", "")
        if spr:
            candidate = spr if os.path.isabs(spr) else os.path.join(ROOT_DIR, spr)
            if self._exists(candidate):
                candidates.append(candidate)

        # 2️⃣ Fallback: global assets lookup (the rest of your old logic below)
        def sanitize(name: str) -> str:
            base = (name or "").strip().lower()
            base = base.replace("♀", "f").replace("♂", "m")
            base = base.replace("’", "").replace("'", "")
            base = re.sub(r"[^\w\-\s\.]", "", base, flags=re.UNICODE)
            base = re.sub(r"\s+", "_", base)
            return base

        species = entry.get("Species") or fallback_species or ""
        base = sanitize(species)
        formname = (entry.get("FormName", "") or "").lower()

        suffix = ""
        if "mega " in formname:
            if "mega x" in formname: suffix = "-mega-x"
            elif "mega y" in formname: suffix = "-mega-y"
            else: suffix = "-mega"
        elif "gigantamax" in formname or "gmax" in formname:
            suffix = "-gmax"
        elif "alolan" in formname: suffix = "-alola"
        elif "galarian" in formname: suffix = "-galar"
        elif "hisuian" in formname: suffix = "-hisui"
        elif "paldean" in formname: suffix = "-paldea"
        else:
            custom = sanitize(formname)
            if custom:
                suffix = f"-{custom}"

        exts = [".png", ".jpg", ".jpeg", ".gif", ".webp"]
        for ext in exts:
            if suffix:
                candidates.append(os.path.join(ASSETS_SPRITES, f"{base}{suffix}{ext}"))
            candidates.append(os.path.join(ASSETS_SPRITES, f"{base}{ext}"))

        # 3️⃣ Final fallback — icon if all else fails
        local_icon = entry.get("__icon_local")
        if local_icon and os.path.isfile(local_icon):
            candidates.append(local_icon)

        return candidates

    def _first_existing(self, paths: List[str]) -> Optional[str]:
        for p in paths:
            if self._exists(p):
                return p
        return None

    def _pix_icon(self, mon: dict) -> QPixmap:
        path = self._resolve_icon_path(mon)
        pm = QPixmap(path)
        if pm.isNull():
            placeholder = QPixmap(32, 32)
            placeholder.fill(QColor("#cccccc"))
            return placeholder
        return pm

    def _pix_type(self, typename: str) -> Optional[QPixmap]:
        path = os.path.join(ASSETS_TYPES, f"{typename.lower()}.png")
        return self._pix(path, 32, 14)

    def _pix_sprite(self, entry: dict, fallback_species: str = "") -> Optional[QPixmap]:
        path = self._first_existing(self._resolve_sprite_candidates(entry, fallback_species))
        if not path:
            return None
        return self._pix(path, 96, 96)
    
    def _populate_family_tree(self, entry: dict):
        """Populate the Alternate Forms section with clickable boxes + selection highlight."""
        # Clear previous
        while self.family_row.count():
            item = self.family_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        entry_path = entry.get("__path", "")
        if not entry_path:
            return

        # Determine current active path (what's selected)
        current_path = self.current_entry_path or entry_path

        # --- Find the base species folder (root of all forms) ---
        # Example: if we're in dex/0026_Raichu/forms/1#alolan/entry.json
        # we want dex/0026_Raichu/
        base_dir = entry_path
        while True:
            parent = os.path.dirname(base_dir)
            if parent.endswith("forms"):
                base_dir = os.path.dirname(parent)
                break
            if os.path.basename(parent) == "dex":
                break
            base_dir = parent

        # Path to base entry.json
        base_entry_path = os.path.join(base_dir, "entry.json")
        if not os.path.isfile(base_entry_path):
            return

        # Load base entry
        try:
            with open(base_entry_path, "r", encoding="utf-8") as f:
                base_entry = json.load(f)
                base_entry["__path"] = base_entry_path
        except Exception:
            return

        # Collect base + all form entries
        all_members = [base_entry]

        forms_dir = os.path.join(base_dir, "forms")
        if os.path.isdir(forms_dir):
            for root, dirs, _ in os.walk(forms_dir):
                for d in sorted(dirs):
                    form_json = os.path.join(root, d, "entry.json")
                    if os.path.isfile(form_json):
                        try:
                            with open(form_json, "r", encoding="utf-8") as f:
                                form_entry = json.load(f)
                                form_entry["__path"] = form_json
                                all_members.append(form_entry)
                        except Exception:
                            pass

        # --- Build clickable boxes ---
        for member in all_members:
            form_path = member.get("__path", "")
            name = member.get("FormName") or member.get("Species", "")
            pm = self._pix_sprite(member, fallback_species=base_entry.get("Species", ""))
            if not pm:
                blank = QPixmap(64, 64)
                blank.fill(QColor("#eeeeee"))
                pm = blank

            box = ClickableFormBox(form_path, pm, name)
            box.clicked.connect(self._on_form_box_clicked)

            # Highlight the currently active form
            if os.path.normpath(form_path) == os.path.normpath(current_path):
                box.setStyleSheet("""
                    QFrame {
                        border: 2px solid #3daee9;
                        border-radius: 6px;
                        background: #e9f6ff;
                    }
                """)

            self.family_row.addWidget(box)


    def _select_species_by_name(self, name: str):
        """Find a Pokémon in the tree by its Species name and select it."""
        def find_item(tree, text):
            for i in range(tree.topLevelItemCount()):
                item = tree.topLevelItem(i)
                if item.text(0).strip().lower() == text.lower():
                    return item
                for j in range(item.childCount()):
                    child = item.child(j)
                    if child.text(0).strip().lower() == text.lower():
                        return child
            return None

        item = find_item(self.tree, name)
        if item:
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
            self.load_selected()

    # -------------------- Evolution Chart Builder --------------------
    def _build_species_index(self):
        """Build a quick {species name -> entry dict} lookup, preferring base forms."""
        index = {}
        def collect(mon):
            if not mon:
                return
            name = mon.get("Species", "").strip()
            if name and name not in index:
                index[name] = mon   # only set once — keep base
            for f in mon.get("Forms", []) or []:
                collect(f)
        for sp in self.data:
            collect(sp)
        return index


    def _find_family_members(self, species_name: str, include_noncanon=True):
        """Return all connected family members (pre/post evolutions)."""
        index = self._build_species_index()
        visited, stack = set(), [species_name]
        family = {}

        while stack:
            cur = stack.pop()
            if cur in visited: continue
            visited.add(cur)
            node = index.get(cur)
            if not node: continue
            family[cur] = node

            # backward link
            evo_from = node.get("EvolvesFrom", {})
            if isinstance(evo_from, dict):
                parent = evo_from.get("Species")
                if parent and parent not in visited:
                    stack.append(parent)

            # forward links (Evolutions array)
            for evo in node.get("Evolutions", []) or []:
                nxt = evo.get("To")
                if nxt and nxt not in visited:
                    stack.append(nxt)

            # cross-check: any species claiming this as parent
            for other_name, other in index.items():
                evof = other.get("EvolvesFrom", {})
                if isinstance(evof, dict) and evof.get("Species") == cur:
                    stack.append(other_name)

        # filter canon if needed
        if not include_noncanon:
            family = {k: v for k, v in family.items() if v.get("Canon", True)}
        return family

    # -------------------- Evolution Utilities --------------------
    def _get_family_from_evos(self, species):
        """Return ordered list of connected species in family (from evolutions.json)."""
        family_name = None
        for fam, data in self.evolution_links.items():
            all_names = [data.get("Root", "")] + [c["From"] for c in data["Chain"]] + [
                t for c in data["Chain"] for t in sum(
                    [[x["Species"] if isinstance(x, dict) else x for x in c.get("To", [])]], []
                )
            ]
            if species in all_names:
                family_name = fam
                break
        if not family_name:
            return [species]

        chain = self.evolution_links[family_name]["Chain"]
        edges = []
        for c in chain:
            from_s = c["From"]
            for t in c.get("To", []):
                if isinstance(t, dict):
                    to_s = t.get("Species")
                else:
                    to_s = t
                edges.append((from_s, to_s))

        # deduplicate and build order
        ordered = []
        seen = set()
        root = self.evolution_links[family_name].get("Root", chain[0]["From"])
        cur = root
        while cur and cur not in seen:
            ordered.append(cur)
            seen.add(cur)
            nxt = [t for f, t in edges if f == cur]
            if not nxt:
                break
            cur = nxt[0]
        return ordered

    def _family_graph_from_links(self, focus_species: str, include_noncanon: bool = True):
        """
        Build (root, graph, nodes) from data/evolutions.json.
        Graph keys are lowercase names.  Nodes keeps original casing.
        """
        if not self.evolution_links:
            return (None, {}, set())

        index = self._build_species_index()
        norm = lambda s: (s or "").strip().lower()

        # ---- find which family contains the target species ----
        fam_key = None
        for fam_name, fam in self.evolution_links.items():
            all_names = set()
            all_names.add(fam.get("Root", ""))
            for step in fam.get("Chain", []):
                all_names.add(step.get("From", ""))
                for t in step.get("To", []):
                    all_names.add(t.get("Species") if isinstance(t, dict) else t)
            if norm(focus_species) in {norm(x) for x in all_names}:
                fam_key = fam_name
                break
        if not fam_key:
            return (None, {}, set())

        fam = self.evolution_links[fam_key]
        root = fam.get("Root") or focus_species

        # ---- build undirected graph for easy layout ----
        graph: dict[str, set[str]] = {}
        for step in fam.get("Chain", []):
            frm = step.get("From", "")
            tos = []
            for t in step.get("To", []):
                tos.append(t.get("Species") if isinstance(t, dict) else t)
            for to in tos:
                a, b = norm(frm), norm(to)
                if not a or not b:
                    continue
                graph.setdefault(a, set()).add(b)
                graph.setdefault(b, set()).add(a)

        nodes = {n for pair in graph.values() for n in pair} | set(graph.keys())
        return (root, graph, nodes)




    def populate_evo_chart(self, entry_path: str):
        """Render the Evolution Chart tab — auto-builds horizontal chain with arrows."""
        from PySide6.QtWidgets import QWidget, QLabel, QVBoxLayout, QHBoxLayout, QSizePolicy
        from PySide6.QtGui import QPixmap, QColor
        from PySide6.QtCore import Qt
        import re
        from collections import deque, defaultdict

        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setAlignment(Qt.AlignHCenter)
        layout.setSpacing(40)

        # --- find current species name (base species if a form is selected) ---
        current_species = None
        for sp in self.data:
            if sp.get("__path") == entry_path or any(
                f.get("__path") == entry_path for f in sp.get("Forms", [])
            ):
                current_species = sp.get("Species")
                break
        if not current_species:
            self.evo_scroll.setWidget(container)
            return

        include_noncanon = self.evo_toggle.isChecked()
        index = self._build_species_index()
        norm = lambda s: (s or "").strip().lower()

        # --- 1) Prefer central evolutions.json store ---
        root, graph, nodes = self._family_graph_from_links(current_species, include_noncanon)
        use_links = bool(root and graph)

        print(f"[DEBUG] Chart start for {current_species!r}")
        print(f"[DEBUG] use_links={use_links} | evolutions.json entries={len(self.evolution_links)}")
        if root:
            print(f"[DEBUG] Root={root}")
        print(f"[DEBUG] Graph keys={list(graph.keys())[:10]}")

        # --- 2) Fallback to per-entry EvolvesFrom/Evolutions if evolutions.json missing ---
        if not use_links or not self.evolution_links:
            graph = {}
            for name, node in index.items():
                if not include_noncanon and not node.get("Canon", True):
                    continue
                me = norm(name)
                for evo in (node.get("Evolutions") or []):
                    to_name = norm(evo.get("To"))
                    if not to_name:
                        continue
                    graph.setdefault(me, set()).add(to_name)
                    graph.setdefault(to_name, set()).add(me)
                evo_from = node.get("EvolvesFrom", {})
                if isinstance(evo_from, dict):
                    parent = norm(evo_from.get("Species"))
                    if parent:
                        graph.setdefault(me, set()).add(parent)
                        graph.setdefault(parent, set()).add(me)

            print(f"[DEBUG] Fallback graph built | nodes={len(graph)}")

            # climb to root
            cur = norm(current_species)
            seen = set()
            while True:
                if cur in seen:
                    break
                seen.add(cur)
                node = None
                for k, v in index.items():
                    if norm(k) == cur:
                        node = v
                        break
                if not node:
                    break
                ef = node.get("EvolvesFrom", {})
                parent = norm(ef.get("Species")) if isinstance(ef, dict) else ""
                if not parent or parent == cur:
                    break
                cur = parent
            root = cur

        # --- build ordered chain from root outward ---
        levels = defaultdict(list)
        visited = set()
        q = deque([(norm(root), 0)])
        while q:
            n, d = q.popleft()
            if n in visited:
                continue
            visited.add(n)
            levels[d].append(n)
            for nxt in sorted(graph.get(n, [])):
                if nxt not in visited:
                    q.append((nxt, d + 1))

        # --- flatten to horizontal sequence (each level = one column) ---
        for depth in sorted(levels.keys()):
            col_widget = QWidget()
            col_layout = QVBoxLayout(col_widget)
            col_layout.setAlignment(Qt.AlignHCenter)
            col_layout.setSpacing(6)

            for lname in levels[depth]:
                mon = None
                canon_key = None
                lname_norm = lname.strip().lower()

                # Case-insensitive match
                for k in index.keys():
                    if k.strip().lower() == lname_norm:
                        mon = index[k]
                        canon_key = k
                        break

                # Fallback: strip punctuation/accents
                if not mon:
                    lname_simple = re.sub(r"[^\w\s-]", "", lname_norm)
                    for k in index.keys():
                        k_simple = re.sub(r"[^\w\s-]", "", k.lower())
                        if lname_simple == k_simple:
                            mon = index[k]
                            canon_key = k
                            break

                # If still missing, render placeholder
                if not mon:
                    canon_key = lname.capitalize()
                    mon = {"Species": canon_key, "Canon": True, "BaseStats": {}, "Typing": []}
                    print(f"[WARN] Missing species {canon_key} not found in memory, placeholder rendered.")

                if not include_noncanon and not mon.get("Canon", True):
                    continue

                # --- sprite box ---
                pm = self._pix_sprite(dict(mon), fallback_species=canon_key) or QPixmap(64, 64)
                if pm.isNull():
                    pm = QPixmap(64, 64)
                    pm.fill(QColor("#ccc"))

                spr = QLabel()
                spr.setPixmap(pm)
                spr.setAlignment(Qt.AlignCenter)
                spr.setFixedSize(64, 64)
                spr.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                spr.mousePressEvent = (lambda e, n=canon_key: self._jump_to_species(n))
                col_layout.addWidget(spr, alignment=Qt.AlignHCenter)

                # --- name label ---
                lbl = QLabel(mon.get("Species", canon_key))
                lbl.setAlignment(Qt.AlignCenter)
                lbl.setStyleSheet("font-weight:600; font-size:9pt;")
                col_layout.addWidget(lbl)

            layout.addWidget(col_widget)

            # --- arrow between columns ---
            if depth < len(levels) - 1:
                arrow_col = QWidget()
                arrow_layout = QVBoxLayout(arrow_col)
                arrow_layout.setAlignment(Qt.AlignHCenter)
                arrow = QLabel("➜")
                arrow.setStyleSheet("font-size:28px; color:#555;")
                arrow_layout.addWidget(arrow)
                layout.addWidget(arrow_col)

        # --- finalize ---
        self.evo_scroll.setWidget(container)
        self.evo_scroll.setWidgetResizable(True)




    def _on_form_box_clicked(self, form_path: str):
        """Handle clicking a form box — select its corresponding item in the left tree."""
        try:
            # Iterate all items recursively
            matches = self.tree.findItems("", Qt.MatchContains | Qt.MatchRecursive)
            for item in matches:
                meta = item.data(0, Qt.UserRole)
                if not isinstance(meta, dict):
                    continue
                entry_path = meta.get("entry_path")
                if entry_path and os.path.normpath(entry_path) == os.path.normpath(form_path):
                    self.tree.setCurrentItem(item)
                    self.tree.scrollToItem(item)
                    print(f"[INFO] Selected form in tree: {item.text(0)}")
                    return

            QMessageBox.warning(self, "Form Not Found", "Could not locate this form in the list.")
        except Exception as e:
            import traceback
            print(traceback.format_exc())
            QMessageBox.critical(self, "Selection Error", f"Failed to select form:\n{e}")


    def _row_widget(self, mon: dict) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(4, 1, 4, 1)
        lay.setSpacing(6)

        # Dex ID (base species only)
        if not mon.get("FormName"):
            did = mon.get("DexID")
            if isinstance(did, int): dex_text = f"#{did:03d}"
            elif isinstance(did, str): dex_text = f"#{did}"
            else: dex_text = "#——"
            dex_label = QLabel(dex_text)
            dex_label.setStyleSheet("color:#777; font-weight:500; max-width:42px; font-size:7pt;")
            lay.addWidget(dex_label)

        # Icon
        icon_label = IconLabel()
        pm = self._pix_icon(mon)
        icon_label.setFixedSize(32, 32)
        icon_label.setAlignment(Qt.AlignCenter)
        icon_label.setScaledContents(False)
        icon_label.setPixmap(pm)
        lay.addWidget(icon_label)
        lay.addSpacing(4)

        # Name / Form
        display_name = mon.get("FormName") or mon.get("Species", "Unknown")
        name_label = QLabel(display_name)
        name_label.setStyleSheet("font-weight:500; font-size:10pt; min-width:130px;")
        if mon.get("FormName"):
            self.style_form_label(name_label, mon.get("FormName",""))
        lay.addWidget(name_label, 1)

        # Type chips
        types = mon.get("Typing", [])
        if isinstance(types, str):
            types = [t.strip() for t in types.split(",") if t.strip()]
        for t in types:
            tpix = self._pix_type(t)
            if tpix:
                tlabel = QLabel(); tlabel.setPixmap(tpix)
                lay.addWidget(tlabel)

        return w

    def refresh_tree(self):
        self.tree.clear()
        tag_filter = self.filter_tag.currentText()
        region_filter = self.filter_region.currentText()
        self.filters_active = not (tag_filter == "All" and region_filter == "All")
        search = self.search_text
        include_noncanon = getattr(self.evo_toggle, "isChecked", lambda: True)()

        self.set_edit_enabled(True)
        self.edit_hint.setText("")

        def form_matches(f: dict) -> bool:
            tags = f.get("Tags", [])
            region = f.get("Region", "")
            tag_ok = (tag_filter == "All") or (tag_filter in tags)
            region_ok = (region_filter == "All") or (region_filter == region)
            return tag_ok and region_ok

        def base_matches(mon: dict) -> bool:
            if region_filter == "All":
                return True
            return mon.get("Region", "") == region_filter

        def collect_forms(forms, out_list, root_idx, prefix_path):
            for j, f in enumerate(forms):
                path = [root_idx] + prefix_path + [j]
                name = f.get("FormName", "")
                if form_matches(f):
                    out_list.append((path, name, f))
                collect_forms(f.get("Forms", []), out_list, root_idx, prefix_path + [j])

        # Normal nested (editing enabled)
        if not self.filters_active:
            for i, mon in enumerate(self.data):
                if not include_noncanon and not mon.get("Canon", True):
                    continue
                if search:
                    sp = (mon.get("Species", "") or "").lower()
                    form_names = [ (f.get("FormName","") or "").lower() for f in mon.get("Forms", []) ]
                    if (search not in sp) and not any(search in fn for fn in form_names):
                        continue

                # --- create visible base species row ---
                base_item = QTreeWidgetItem(self.tree)
                base_item.setData(0, Qt.UserRole, {
                    "path": [i],
                    "is_root": True,
                    "entry_path": mon.get("__path", "")
                })
                # show full row widget (Dex #, icon, name, types)
                self.tree.setItemWidget(base_item, 0, self._row_widget(mon))

                # --- add its forms recursively ---
                self._add_forms_to_tree(mon.get("Forms", []), base_item,
                                        root_idx=i, prefix_path=[], root_species=mon)

            self.clear_fields()
            self.tree.collapseAll()
            return

        # Filtered flat list
        for i, mon in enumerate(self.data):
            if tag_filter == "All" and base_matches(mon):
                base = QTreeWidgetItem(self.tree)
                base.setData(0, Qt.UserRole, {"path": [i], "is_root": True})
                self.tree.setItemWidget(base, 0, self._row_widget(mon))

            matches = []
            collect_forms(mon.get("Forms", []), matches, root_idx=i, prefix_path=[])
            for path, _name, form_node in matches:
                row = QTreeWidgetItem(self.tree)
                row.setData(0, Qt.UserRole, {
                    "path": path,
                    "is_root": False,
                    "entry_path": form_node.get("__path", "")
                })
                merged = deepcopy(form_node)
                for k, v in mon.items():
                    if k not in merged or merged[k] in (None, "", [], {}, 0):
                        merged[k] = v
                self.tree.setItemWidget(row, 0, self._row_widget(merged))

        self.clear_fields()

    def _add_forms_to_tree(self, forms, parent_item, root_idx: int, prefix_path: list, root_species: dict):
        for j, f in enumerate(forms):
            if self.search_text:
                s = self.search_text
                if s not in (f.get("FormName","") or "").lower() and s not in (f.get("Species","") or "").lower():
                    continue

            merged = deepcopy(f)
            for k, v in root_species.items():
                if k not in merged or merged[k] in (None, "", [], {}, 0):
                    merged[k] = v

            child = QTreeWidgetItem(parent_item)
            path = [root_idx] + prefix_path + [j]
            child.setData(0, Qt.UserRole, {
                "path": path,
                "is_root": False,
                "entry_path": f.get("__path", "")
            })
            self.tree.setItemWidget(child, 0, self._row_widget(merged))
            self._add_forms_to_tree(f.get("Forms", []), child, root_idx, prefix_path + [j], root_species)

    # ---------------------- Selection / Details ----------------------
    def find_path(self, item: QTreeWidgetItem) -> List[int]:
        path = []
        while item:
            parent = item.parent()
            if parent:
                path.insert(0, parent.indexOfChild(item))
            else:
                path.insert(0, self.tree.indexOfTopLevelItem(item))
            item = parent
        return path

    def get_entry_by_path(self, path: List[int]) -> dict:
        node = self.data[path[0]]
        for i in path[1:]:
            node = node.get("Forms", [])[i]
        return node

    def load_selected(self):
        if getattr(self, "unsaved_changes", False):
            self._apply_fields_to_entry()
        items = self.tree.selectedItems()
        if not items:
            return
        item = items[0]
        meta = item.data(0, Qt.UserRole) or {}
        path = meta.get("path")
        is_root = bool(meta.get("is_root"))
        if not path:
            path = self.find_path(item)
            is_root = (len(path) == 1)
        self.selected_path = path
        try:
            entry = self.get_entry_by_path(path)
        except Exception:
            return
        entry = self.get_entry_by_path(path)
        self.current_entry_path = entry.get("__path", "")
        self.populate_right_panel(entry, is_root=is_root and not self.filters_active)
        self.set_edit_enabled(True)
        self.edit_hint.setText("")

    def _block_field_signals(self, block: bool):
        """Enable/disable change signals to prevent false unsaved flags while populating."""
        self._signals_blocked = block
        widgets = [
            self.species_edit, self.formname_edit, self.region_combo,
            self.tags_edit, self.typing_edit, self.notes,
            self.hp, self.atk, self.def_, self.spa, self.spd, self.spe
        ]
        for w in widgets:
            try:
                w.blockSignals(block)
            except Exception:
                pass

    def populate_right_panel(self, entry: dict, is_root: bool):
        """Populate right-side info panel (Summary tab + persistent sections)."""
        # --- prevent false "unsaved" triggers ---
        self._block_field_signals(True)
        try:
            form_name = entry.get("FormName", "")
            dex = entry.get("DexID", "")
            species_name = entry.get("Species", "")

            if not species_name and self.selected_path:
                try:
                    root_entry = self.data[self.selected_path[0]]
                    species_name = root_entry.get("Species", "")
                    if not dex:
                        dex = root_entry.get("DexID", "")
                except Exception:
                    species_name, dex = "", ""

            # --- clear old field values before repopulating ---
            for line in (self.dexid_edit, self.species_edit, self.formname_edit,
                        self.tags_edit, self.typing_edit):
                line.clear()

            # --- Header + form label handling ---
            if not hasattr(self, "header_form_label"):
                self.header_form_label = QLabel()
                self.header_form_label.setStyleSheet(
                    "font-style:italic; color:#444; font-size:16px; margin-top:0px; margin-bottom:0px;"
                )
                parent_layout = self.header_name.parentWidget().layout()
                header_index = parent_layout.indexOf(self.header_name)
                parent_layout.insertWidget(header_index + 1, self.header_form_label)

            self.header_name.setText(species_name or "—")
            self.header_name.setStyleSheet("font-weight:700; font-size:22px; margin-bottom:0px;")

            if form_name:
                self.header_form_label.setText(form_name)
                self.header_form_label.show()
            else:
                self.header_form_label.hide()

            self.header_dex.setText(f"Dex #{dex}" if dex else "")
            self.header_dex.setStyleSheet("color:#666; margin-top:2px;")

            # --- Populate editable Summary fields ---
            if is_root:
                self.dexid_edit.setText(str(entry.get("DexID", "")))
                self.species_edit.setText(entry.get("Species", ""))
                self.formname_edit.setText(entry.get("FormName", ""))
            else:
                root = self.data[self.selected_path[0]]
                self.dexid_edit.setText(root.get("DexID", ""))
                self.species_edit.setText(root.get("Species", ""))
                self.formname_edit.setText(entry.get("FormName", ""))

            region = entry.get("Region", "") or ""
            if region not in REGIONS:
                region = "Unknown Regions"
            self.region_combo.setCurrentIndex(REGIONS.index(region))

            tags = entry.get("Tags", [])
            self.tags_edit.setText(", ".join(tags) if isinstance(tags, list) else str(tags))

            typing_val = entry.get("Typing", "")
            if isinstance(typing_val, list):
                typing_val = ", ".join(typing_val)
            self.typing_edit.setText(typing_val)
            self.canon_check.setChecked(bool(entry.get("Canon", True)))

            # --- Base stats fix ---
            stats = entry.get("BaseStats", {})
            self.hp.setValue(int(stats.get("HP", 0)))
            self.atk.setValue(int(stats.get("Atk", 0)))
            self.def_.setValue(int(stats.get("Def", 0)))
            self.spa.setValue(int(stats.get("SpA", 0)))
            self.spd.setValue(int(stats.get("SpD", 0)))
            self.spe.setValue(int(stats.get("Spe", 0)))

            # Notes
            if hasattr(self, "notes") and isinstance(self.notes, QTextEdit):
                self.notes.setPlainText(entry.get("Notes", "") or "")

        finally:
            self._block_field_signals(False)
            self.unsaved_changes = False

        # --- Sprite preview ---
        pm = self._pix_sprite(entry, fallback_species=self.data[self.selected_path[0]].get("Species", ""))
        if pm:
            self.sprite_label.setPixmap(pm)
        else:
            ph = QPixmap(128, 128)
            ph.fill(QColor("#dddddd"))
            self.sprite_label.setPixmap(ph)

        # --- Update Notes persistent panel ---
        if hasattr(self, "notes") and isinstance(self.notes, QTextEdit):
            self.notes.setPlainText(entry.get("Notes", "") or "")

        # --- Populate Learnset + Locations tabs ---
        entry_path = entry.get("__path", "")
        if entry_path and os.path.isfile(entry_path):
            base_dir = os.path.dirname(entry_path)
            learn_dir = os.path.join(base_dir, "learnsets")
            loc_dir = os.path.join(base_dir, "locations")

            learn_entries = _read_texts_from_dir(learn_dir)
            loc_entries = _read_texts_from_dir(loc_dir)

            learn_text = "\n\n".join(learn_entries) if learn_entries else "No learnset data found."
            loc_text = "\n\n".join(loc_entries) if loc_entries else "No location data found."

            for i in range(self.tabs.count()):
                tab_name = self.tabs.tabText(i)
                if tab_name == "Learnset":
                    child = self.tabs.widget(i).findChild(QLabel)
                    if child:
                        child.setText(learn_text)
                elif tab_name == "Locations":
                    child = self.tabs.widget(i).findChild(QLabel)
                    if child:
                        child.setText(loc_text)
                elif tab_name == "Living Dex":
                    child = self.tabs.widget(i).findChild(QLabel)
                    if child:
                        child.setText("Living Dex tracking unavailable yet.")

        # --- Populate Family Tree section ---
        self._populate_family_tree(entry)
        # --- Populate Evolution Chart tab ---
        self.populate_evo_chart(entry.get("__path", ""))

    # ---------------------- Sprite/Icon Picking (unchanged) ----------------------
    def set_edit_enabled(self, enabled: bool):
        for w in (
            self.dexid_edit, self.species_edit, self.formname_edit,
            self.region_combo, self.tags_edit, self.typing_edit,
            self.hp, self.atk, self.def_, self.spa, self.spd, self.spe,
            self.load_sprite_btn, self.load_icon_btn, self.canon_check
        ):
            w.setEnabled(enabled)



    def pick_sprite_for_current(self):
        """Open file picker within this Pokémon's images/sprite folder."""
        if not self.selected_path:
            return

        entry = self.get_entry_by_path(self.selected_path)
        entry_path = entry.get("__path", "")
        start_dir = ""

        if entry_path and os.path.isfile(entry_path):
            base_dir = os.path.dirname(entry_path)
            start_dir = os.path.join(base_dir, "images", "sprite")
            os.makedirs(start_dir, exist_ok=True)
        else:
            start_dir = os.path.join(ROOT_DIR, "assets", "sprites")

        fname, _ = QFileDialog.getOpenFileName(
            self, "Select Sprite Image", start_dir,
            "Images (*.png *.jpg *.jpeg *.gif *.webp)"
        )
        if not fname:
            return

        try:
            rel = os.path.relpath(fname, ROOT_DIR)
            entry["Sprite"] = rel.replace("\\", "/") if not rel.startswith("..") else fname
        except Exception:
            entry["Sprite"] = fname

        pm = self._pix_sprite(entry, fallback_species=self.data[self.selected_path[0]].get("Species", ""))
        if pm:
            self.sprite_label.setPixmap(pm)
        self.unsaved_changes = self._check_if_dirty()
        self._update_window_title()



    def pick_icon_for_current(self):
        """Open file picker within this Pokémon's images/icon folder."""
        if not self.selected_path:
            return

        entry = self.get_entry_by_path(self.selected_path)
        entry_path = entry.get("__path", "")
        start_dir = ""

        if entry_path and os.path.isfile(entry_path):
            base_dir = os.path.dirname(entry_path)
            start_dir = os.path.join(base_dir, "images", "icon")
            os.makedirs(start_dir, exist_ok=True)
        else:
            start_dir = os.path.join(ROOT_DIR, "assets", "icons")

        fname, _ = QFileDialog.getOpenFileName(
            self, "Select Icon Image", start_dir,
            "Images (*.png *.jpg *.jpeg *.gif *.webp)"
        )
        if not fname:
            return

        try:
            rel = os.path.relpath(fname, ROOT_DIR)
            entry["Icon"] = rel.replace("\\", "/") if not rel.startswith("..") else fname
        except Exception:
            entry["Icon"] = fname

        # refresh current row in tree
        items = self.tree.selectedItems()
        if items:
            item = items[0]
            meta = item.data(0, Qt.UserRole) or {}
            path = meta.get("path") or self.find_path(item)
            try:
                node = self.get_entry_by_path(path)
                self.tree.setItemWidget(item, 0, self._row_widget(node))
            except Exception:
                self.refresh_tree()

    # ---------------------- CRUD ----------------------
        self.unsaved_changes = self._check_if_dirty()
        self._update_window_title()

    def clear_fields(self):
        self.selected_path = []
        self.header_name.setText("—")
        self.header_dex.setText("")
        self.dexid_edit.clear()
        self.species_edit.clear()
        self.formname_edit.clear()
        try:
            self.region_combo.setCurrentIndex(max(0, REGIONS.index("Kanto") if "Kanto" in REGIONS else 0))
        except ValueError:
            self.region_combo.setCurrentIndex(0)
        self.tags_edit.clear()
        self.typing_edit.clear()
        for s in (self.hp, self.atk, self.def_, self.spa, self.spd, self.spe):
            s.setValue(0)
        ph = QPixmap(128, 128); ph.fill(QColor("#dddddd")); self.sprite_label.setPixmap(ph)

    def add_species(self):
        """Add a brand new Pokémon entry safely (no shared references)."""
        template_path = os.path.join(ASSETS_DIR, "template", "entry.json")
        if not os.path.exists(template_path):
            QMessageBox.warning(self, "Missing Template", "Template entry.json not found!")
            return

        # Load the clean template fresh each time
        with open(template_path, "r", encoding="utf-8") as f:
            new_entry = json.load(f)

        # Assign a default species name
        new_name = "NewSpecies"
        new_entry["Species"] = new_name

        # Make sure we don’t inherit anything from the currently selected Pokémon
        # (deepcopy ensures no shared references)
        new_entry = deepcopy(new_entry)

        # Create the new folder under dex/
        new_species_folder = os.path.join(DEX_DIR, new_name)
        os.makedirs(new_species_folder, exist_ok=True)

        # Subfolders we *do* want
        for subdir in ("forms", "icons"):
            os.makedirs(os.path.join(new_species_folder, subdir), exist_ok=True)

        # Write the new entry.json
        entry_path = os.path.join(new_species_folder, "entry.json")
        with open(entry_path, "w", encoding="utf-8") as f:
            json.dump(new_entry, f, indent=2)

        # Add it to memory (fresh object, not linked to current selection)
        self.data.append(new_entry)

        # Refresh the tree and highlight the new species
        self.refresh_tree()
        self._select_species_by_name(new_name)

        QMessageBox.information(self, "New Species Added",
                                f"{new_name} created successfully.")




    def add_form(self):
        """Create a new form under the selected species with SortIndex-based ordering."""
        item = self.tree.currentItem()
        if not item:
            QMessageBox.warning(self, "No Selection", "Please select a Pokémon or form first.")
            return

        meta = item.data(0, Qt.UserRole) or {}
        path = meta.get("path") or self.find_path(item)
        entry = self.get_entry_by_path(path)
        root_entry = self.data[path[0]]
        species_folder = os.path.dirname(root_entry.get("__path", ""))

        # ----- Step 1: Determine SortIndex -----
        forms_dir = os.path.join(species_folder, "forms")
        os.makedirs(forms_dir, exist_ok=True)
        existing_forms = _load_forms_recursive(forms_dir)
        next_index = max([f.get("SortIndex", 0) for f in existing_forms] + [0]) + 1

        form_name = "New Form"
        slug = sanitize_filename(form_name)
        form_folder = slug or f"form-{next_index}"
        abs_dir = os.path.join(forms_dir, form_folder)

        # ----- Step 2: Create folder structure -----
        for sf in [
            os.path.join(abs_dir, "images", "icon"),
            os.path.join(abs_dir, "images", "sprite"),
            os.path.join(abs_dir, "learnsets"),
            os.path.join(abs_dir, "locations")
        ]:
            os.makedirs(sf, exist_ok=True)

        # ----- Step 3: Build form entry -----
        new_form = {
            "FormName": form_name,
            "SortIndex": next_index,
            "Typing": entry.get("Typing", root_entry.get("Typing", [])),
            "Region": entry.get("Region", root_entry.get("Region", "Unknown Regions")),
            "BaseStats": deepcopy(entry.get("BaseStats", root_entry.get("BaseStats", {}))),
            "Abilities": deepcopy(entry.get("Abilities", root_entry.get("Abilities", []))),
            "HiddenAbilities": deepcopy(entry.get("HiddenAbilities", root_entry.get("HiddenAbilities", []))),
            "Tags": [],
            "Notes": "",
            "Sprite": "",
            "Forms": [],
        }

        entry_path = os.path.join(abs_dir, "entry.json")
        _write_json(entry_path, new_form)
        new_form["__path"] = entry_path
        new_form["__icon_local"] = _resolve_icon_for_folder(abs_dir)

        # Insert into memory and refresh
        entry.setdefault("Forms", []).append(new_form)
        self.refresh_tree()
        self.unsaved_changes = self._check_if_dirty()
        self._update_window_title()

    def _jump_to_species(self, species_name: str):
        """Find and select a species in the tree by name."""
        try:
            matches = self.tree.findItems("", Qt.MatchContains | Qt.MatchRecursive)
            for item in matches:
                meta = item.data(0, Qt.UserRole)
                if not isinstance(meta, dict):
                    continue
                entry_path = meta.get("entry_path")
                if not entry_path:
                    continue
                with open(entry_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if data.get("Species") == species_name:
                    self.tree.setCurrentItem(item)
                    self.tree.scrollToItem(item)
                    return
            QMessageBox.warning(self, "Not Found", f"Could not locate {species_name} in tree.")
        except Exception as e:
            import traceback
            print(traceback.format_exc())
            QMessageBox.critical(self, "Navigation Error", f"Failed to locate:\n{e}")

    def edit_evolution_chain(self):
        """Open the quick, intuitive evolution chain editor for the current selection."""
        item = self.tree.currentItem()
        if not item:
            QMessageBox.warning(self, "No Selection", "Select a Pokémon first.")
            return
        meta = item.data(0, Qt.UserRole) or {}
        path = meta.get("path") or self.find_path(item)

        # Only operate in the context of the base species (chain always centers on species root)
        if len(path) > 1:
            # If a form is selected, center the editor on its base species
            path = [path[0]]

        dlg = QuickEvolutionEditorDialog(self, path, self)
        dlg.exec()

        # After closing, reflect changes (chart + tree)
        try:
            entry = self.get_entry_by_path(path)
            self.populate_evo_chart(entry.get("__path",""))
            self.refresh_tree()
            self.unsaved_changes = self._check_if_dirty()
            self._update_window_title()
        except Exception:
            pass



    def _load_evolution_data(self):
        """Load evolutions.json from /data/."""
        if not os.path.exists(EVOS_FILE):
            return {}
        try:
            with open(EVOS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"[WARN] Could not read evolutions.json: {e}")
            return {}
    
    def _save_evolution_data(self):
        """Write evolutions.json to disk."""
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(EVOS_FILE, "w", encoding="utf-8") as f:
            json.dump(self.evolution_links, f, ensure_ascii=False, indent=2)
        print("[INFO] evolutions.json saved.")


    def delete_entry(self):
        """Delete the currently selected species or form from memory and disk."""
        items = self.tree.selectedItems()
        if not items:
            return

        item = items[0]
        meta = item.data(0, Qt.UserRole) or {}
        path = meta.get("path") or self.find_path(item)
        if not path:
            QMessageBox.warning(self, "Delete", "Couldn't resolve the selected entry.")
            return

        # Get entry + labels
        try:
            entry = self.get_entry_by_path(path)
            species = entry.get("Species", "") or "(Unknown)"
            formname = entry.get("FormName", "")
            label = f"{species}" + (f" — {formname}" if formname else "")
            entry_path = entry.get("__path", "")
        except Exception:
            QMessageBox.warning(self, "Delete", "Unable to locate entry data.")
            return

        # Confirm deletion
        ans = QMessageBox.question(
            self,
            "Delete",
            f"Are you sure you want to permanently delete:\n\n{label}\n\nThis cannot be undone.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return

        # Delete folder from disk
        try:
            if entry_path and os.path.exists(entry_path):
                folder = os.path.dirname(entry_path)
                if os.path.isdir(folder):
                    shutil.rmtree(folder)
                    print(f"[INFO] Deleted folder: {folder}")
        except Exception as e:
            QMessageBox.warning(self, "Disk Error", f"Failed to delete folder:\n{e}")

        # Remove from in-memory model
        try:
            if len(path) == 1:
                # Whole species
                del self.data[path[0]]
            else:
                # Form inside species
                parent = self.get_entry_by_path(path[:-1])
                forms = parent.get("Forms", [])
                idx = path[-1]
                if 0 <= idx < len(forms):
                    del forms[idx]
        except Exception as e:
            QMessageBox.warning(self, "Memory Error", f"Failed to remove from memory:\n{e}")

        # Mark dirty + refresh tree
        self.unsaved_changes = True
        if hasattr(self, "_update_window_title"):
            self._update_window_title()

        self.refresh_tree()
        if hasattr(self, "clear_fields"):
            self.clear_fields()

    def reorder_forms(self):
        """Open the Reorder Forms dialog for the selected species."""
        item = self.tree.currentItem()
        if not item:
            QMessageBox.warning(self, "No Selection", "Select a Pokémon species first.")
            return

        meta = item.data(0, Qt.UserRole) or {}
        path = meta.get("path") or self.find_path(item)
        entry = self.get_entry_by_path(path)

        # Determine the root species
        if len(path) == 1:
            species_entry = entry
        else:
            species_entry = self.data[path[0]]

        forms = species_entry.get("Forms", [])
        if not forms:
            QMessageBox.information(self, "No Forms", "This species has no forms to reorder.")
            return

        dlg = ReorderFormsDialog(forms, self)
        if dlg.exec() == QDialog.Accepted:
            dlg.apply_new_order()
            self.refresh_tree()
            self.unsaved_changes = self._check_if_dirty()
            self._update_window_title()
            QMessageBox.information(self, "Order Updated", "Form order updated in memory.\nRemember to Save to make it permanent.")


    def open_entry_folder(self):
        """Open the folder for the currently selected Pokémon or form in Explorer."""
        try:
            entry = self.get_entry_by_path(self.selected_path)
            if not entry:
                QMessageBox.warning(self, "No Entry", "No Pokémon is currently selected.")
                return

            # Determine correct folder
            if "__path" in entry and entry["__path"]:
                folder = os.path.dirname(entry["__path"])
            else:
                dexid = str(entry.get("DexID") or "")
                folder = _ensure_species_folder(dexid, entry.get("Species", ""))

            if os.path.isdir(folder):
                subprocess.Popen(f'explorer "{folder}"')
            else:
                QMessageBox.warning(self, "Folder Missing", f"Cannot find folder:\n{folder}")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to open folder:\n{e}")


    def _apply_fields_to_entry(self):
        """Copy current right-panel field values into the selected entry dict before saving."""
        if self.signalsBlocked():
            return
        if not self.selected_path:
            return
        try:
            entry = self.get_entry_by_path(self.selected_path)
        except Exception:
            return

        if not self.current_entry_path or self.current_entry_path != entry.get("__path", ""):
            return  # prevent cross-writing into previous selection

        entry["DexID"] = self.dexid_edit.text().strip()
        entry["Species"] = self.species_edit.text().strip()
        entry["FormName"] = self.formname_edit.text().strip()
        entry["Region"] = self.region_combo.currentText()

        entry["Tags"] = [t.strip() for t in self.tags_edit.text().split(",") if t.strip()]
        entry["Typing"] = [t.strip() for t in self.typing_edit.text().split(",") if t.strip()]
        entry["Canon"] = self.canon_check.isChecked()

        entry["BaseStats"] = {
            "HP": self.hp.value(),
            "Atk": self.atk.value(),
            "Def": self.def_.value(),
            "SpA": self.spa.value(),
            "SpD": self.spd.value(),
            "Spe": self.spe.value(),
        }

        if hasattr(self, "notes"):
            entry["Notes"] = self.notes.toPlainText()

        self.unsaved_changes = True

    
    def _on_field_edited(self):
        """Mark current entry as edited and update in-memory data."""
        # Ignore noise if signals are intentionally blocked
        if getattr(self, "_signals_blocked", False):
            return
        self._apply_fields_to_entry()
        self.unsaved_changes = self._check_if_dirty()
        self._update_window_title()
        self.unsaved_changes = True

    def _update_window_title(self):
        """Update the title of the real top-level window."""
        base_title = "UltDex 5.1 – Modular Dex Viewer"
        title = base_title + ("  *unsaved changes*" if getattr(self, "unsaved_changes", False) else "")
        window = self.window()           # this fetches the actual top-level QMainWindow
        if window:
            window.setWindowTitle(title)

    def _check_if_dirty(self) -> bool:
        """Compare current in-memory dex data against last saved snapshot."""
        import json
        from copy import deepcopy

        def strip_internal(d):
            if isinstance(d, dict):
                return {
                    k: strip_internal(v)
                    for k, v in d.items()
                    if not k.startswith("__") and not k.startswith("_uid")
                }
            elif isinstance(d, list):
                return [strip_internal(x) for x in d]
            return d

        try:
            if self._saved_state is None:
                return False
            saved_clean = strip_internal(deepcopy(self._saved_state))
            current_clean = strip_internal(deepcopy(self.data))
            return json.dumps(saved_clean, sort_keys=True) != json.dumps(current_clean, sort_keys=True)
        except Exception as e:
            print(f"[WARN] Dirty check failed: {e}")
            return True
    

    def save_changes(self):
        """Persist current in-memory data to modular entry.json files (creates folders as needed)."""
        try:
            # Persist current Notes edits if any
            if hasattr(self, "notes") and self.selected_path:
                try:
                    entry = self.get_entry_by_path(self.selected_path)
                    entry["Notes"] = self.notes.toPlainText()
                except Exception:
                    pass

            # --- Write to disk ---
            disk_species = set(os.listdir(DEX_DIR)) if os.path.isdir(DEX_DIR) else set()
            written_species = set()

            for mon in self.data:
                dexid = str(mon.get("DexID") or "")
                folder = ""
                if "__path" in mon and mon["__path"]:
                    folder = os.path.dirname(mon["__path"])
                    if not os.path.isdir(folder):
                        folder = _ensure_species_folder(dexid, mon.get("Species", ""))
                else:
                    folder = _ensure_species_folder(dexid, mon.get("Species", ""))
                    mon["__path"] = os.path.join(folder, "entry.json")

                _save_entry_recursive(mon)
                written_species.add(os.path.basename(folder))

            # Remove orphaned species folders not present in memory
            for folder_name in sorted(disk_species):
                if folder_name not in written_species:
                    candidate = os.path.join(DEX_DIR, folder_name)
                    try:
                        shutil.rmtree(candidate)
                        print(f"[INFO] Deleted removed species folder: {candidate}")
                    except Exception as e:
                        print(f"[WARN] Could not delete {candidate}: {e}")

            # --- Refresh snapshot + title ---
            self._saved_state = deepcopy(self.data)
            self.unsaved_changes = False
            self._update_window_title()

            QMessageBox.information(self, "Saved", "Changes saved to modular /dex/ folders.")
            self.load_file()

        except Exception as e:
            QMessageBox.critical(self, "Save Error", f"Failed to save modular data:\n{e}")

    
    def closeEvent(self, event):
        """Prompt to save before quitting if there are unsaved changes."""
        if getattr(self, "unsaved_changes", False):
            reply = QMessageBox.question(
                self,
                "Unsaved Changes",
                "Save changes before leaving?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            if reply == QMessageBox.Yes:
                self.save_changes()
                event.accept()
            elif reply == QMessageBox.No:
                event.accept()
            else:
                event.ignore()
        else:
            event.accept()


# ---------------------- Run App ----------------------
if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = DexViewerFast()
    w.show()
    sys.exit(app.exec())


def _check_if_dirty(self) -> bool:
    """Compare current in-memory dex data against last saved snapshot."""
    import json
    from copy import deepcopy

    def strip_internal(d):
        if isinstance(d, dict):
            return {k: strip_internal(v) for k, v in d.items()
                    if not k.startswith("__") and not k.startswith("_uid")}
        elif isinstance(d, list):
            return [strip_internal(x) for x in d]
        return d

    try:
        if self._saved_state is None:
            return False
        saved_clean = strip_internal(deepcopy(self._saved_state))
        current_clean = strip_internal(deepcopy(self.data))
        return json.dumps(saved_clean, sort_keys=True) != json.dumps(current_clean, sort_keys=True)
    except Exception as e:
        print(f"[WARN] Dirty check failed: {e}")
        return True
