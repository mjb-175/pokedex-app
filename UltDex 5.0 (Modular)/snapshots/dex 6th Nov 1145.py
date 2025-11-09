# dex.py — UltDex 4.0 Family Viewer (species visibility fixed)
# Displays ALL species in /dex/ directory; Family used only for right panel.

import os, sys, json, re
from collections import defaultdict
from typing import Dict, List
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QTreeWidget, QTreeWidgetItem,
    QSplitter, QTextEdit, QScrollArea
)
from PySide6.QtCore import Qt

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
DEX_DIR = os.path.join(ROOT_DIR, "dex")

# ---------------------- Helpers ----------------------
def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def list_dirs(path):
    try:
        return [os.path.join(path, d) for d in os.listdir(path)
                if os.path.isdir(os.path.join(path, d))]
    except Exception as e:
        print(f"[ERROR] Cannot list {path}: {e}")
        return []

def natural_key(path):
    m = re.match(r"^(\d+)[#_]", os.path.basename(path))
    return int(m.group(1)) if m else 9999

# ---------------------- Loader ----------------------
class DexLoader:
    def __init__(self):
        self.species: Dict[str, dict] = {}
        self.evolves_to = defaultdict(list)
        self.evolves_from = defaultdict(list)
        self.families = defaultdict(list)

    def load_forms(self, forms_dir: str) -> List[dict]:
        forms = []
        if not os.path.isdir(forms_dir):
            return forms
        for fpath in sorted(list_dirs(forms_dir), key=natural_key):
            entry_path = os.path.join(fpath, "entry.json")
            entry = read_json(entry_path) if os.path.exists(entry_path) else {}
            if not entry:
                print(f"[WARN] Missing entry.json in {fpath}")
                continue
            entry["Forms"] = self.load_forms(os.path.join(fpath, "forms"))
            forms.append(entry)
        return forms

    def load_all(self):
        if not os.path.isdir(DEX_DIR):
            print(f"[ERROR] Missing folder: {DEX_DIR}")
            return

        print(f"[DEBUG] Scanning DEX_DIR: {DEX_DIR}")
        top_dirs = sorted(list_dirs(DEX_DIR))
        print(f"[DEBUG] Found {len(top_dirs)} species folders: {[os.path.basename(d) for d in top_dirs]}")

        for spath in top_dirs:
            entry_path = os.path.join(spath, "entry.json")
            if not os.path.exists(entry_path):
                print(f"[WARN] No entry.json in {spath}")
                continue
            data = read_json(entry_path)
            if not data:
                print(f"[WARN] Could not read data for {spath}")
                continue
            data["Forms"] = self.load_forms(os.path.join(spath, "forms"))
            name = data.get("Species", os.path.basename(spath))
            self.species[name] = data

        # Build relationships and families
        for name, data in self.species.items():
            fam = data.get("Family")
            if fam:
                self.families[fam].append(name)
            ev_from = data.get("EvolvesFrom")
            evos = data.get("Evolutions", [])
            if ev_from and ev_from.get("Species"):
                p = ev_from["Species"]
                self.evolves_to[p].append({
                    "To": name,
                    "Method": ev_from.get("Method"),
                    "Item": ev_from.get("Item"),
                    "Conditions": ev_from.get("Conditions", [])
                })
                self.evolves_from[name].append(p)
            for e in evos:
                tgt = e.get("To")
                if tgt:
                    self.evolves_to[name].append(e)
                    self.evolves_from[tgt].append(name)

# ---------------------- GUI ----------------------
class DexViewer(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("UltDex 4.0 — Full Species Viewer")
        self.resize(1150, 750)

        self.loader = DexLoader()
        self.loader.load_all()

        layout = QVBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)
        layout.addWidget(splitter, 1)

        # ---- Left Tree ----
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        splitter.addWidget(self.tree)
        self.populate_tree()
        self.tree.itemSelectionChanged.connect(self.on_select)

        # ---- Right Panel ----
        self.right_area = QScrollArea()
        self.right_area.setWidgetResizable(True)
        splitter.addWidget(self.right_area)

        self.right_widget = QTextEdit()
        self.right_widget.setReadOnly(True)
        self.right_area.setWidget(self.right_widget)

    def populate_tree(self):
        """Show every Pokémon and form, no Family grouping."""
        self.tree.clear()
        if not self.loader.species:
            self.tree.addTopLevelItem(QTreeWidgetItem(["[No Pokémon found in /dex/]"]))
            return
        for name in sorted(self.loader.species.keys()):
            data = self.loader.species[name]
            label = f"{data.get('DexID', '')} {name}".strip()
            if not data.get("Canon", True):
                label += " ✶"
            item = QTreeWidgetItem([label])
            item.setData(0, Qt.UserRole, name)
            self.tree.addTopLevelItem(item)
            self.add_forms(item, data.get("Forms", []))

    def add_forms(self, parent, forms):
        for f in forms:
            label = f.get("FormName", "Form")
            if not f.get("Canon", True):
                label += " ✶"
            sub = QTreeWidgetItem([label])
            sub.setData(0, Qt.UserRole, f)
            parent.addChild(sub)
            if f.get("Forms"):
                self.add_forms(sub, f["Forms"])

    def on_select(self):
        items = self.tree.selectedItems()
        if not items:
            return
        itm = items[0]
        data = itm.data(0, Qt.UserRole)
        mon = self.loader.species.get(data, {}) if isinstance(data, str) else data
        self.show_species(mon)

    def show_species(self, mon):
        if not mon:
            self.right_widget.setText("No data available.")
            return
        name = mon.get("Species") or mon.get("FormName", "Unknown")
        region = mon.get("Region", "")
        typing = ", ".join(mon.get("Typing", []))
        stats = mon.get("BaseStats", {})
        stats_txt = ", ".join(f"{k}:{v}" for k, v in stats.items() if v)
        notes = mon.get("Notes", "")
        canon = "Canonical" if mon.get("Canon", True) else "Non-Canonical"

        text = [f"<b>{name}</b> — {canon}"]
        if region: text.append(f"<br><i>Region:</i> {region}")
        if typing: text.append(f"<br><i>Type:</i> {typing}")
        if stats_txt: text.append(f"<br><i>Base Stats:</i> {stats_txt}")

        # Evolves From
        evf = mon.get("EvolvesFrom")
        if evf and evf.get("Species"):
            desc = " ".join(p for p in [
                evf.get("Method",""), evf.get("Item",""),
                " | ".join(evf.get("Conditions",[]))
            ] if p)
            text.append(f"<br><br><b>Evolves From:</b> {evf['Species']} ({desc})")

        # Evolutions
        evos = mon.get("Evolutions", [])
        if evos:
            text.append("<br><br><b>Evolutions:</b>")
            for e in evos:
                to = e.get("To")
                desc = " ".join(p for p in [
                    e.get("Method",""), e.get("Item",""),
                    " | ".join(e.get("Conditions",[]))
                ] if p)
                text.append(f"<br>→ {to} ({desc})")

        # Family (right panel only)
        fam = mon.get("Family")
        if fam:
            text.append(f"<br><br><hr><b>Family: {fam}</b><br>")
            text.append(self.build_family_chain(fam))

        if notes:
            text.append("<br><br><b>Notes:</b><br>" + notes)
        self.right_widget.setHtml("<br>".join(text))

    def build_family_chain(self, fam):
        """Build readable family evolution chain (canon / non-canon)."""
        members = self.loader.families.get(fam, [])
        if not members:
            return "[No family data]"
        canon, noncanon = [], []
        for m in members:
            data = self.loader.species.get(m)
            if not data: continue
            (canon if data.get("Canon", True) else noncanon).append(m)

        html = []
        if canon:
            html.append("<b>Evolutionary Family</b><br>")
            html.extend(self.describe_family(canon))
        if noncanon:
            html.append("<br><b>Evolutionary Family (Non-Canon)</b><br>")
            html.extend(self.describe_family(noncanon))
        return "<br>".join(html)

    def describe_family(self, mons):
        out, seen = [], set()
        for m in mons:
            data = self.loader.species.get(m)
            if not data:
                continue
            evf = data.get("EvolvesFrom", {})
            if evf.get("Species"):
                cond = " ".join(p for p in [
                    evf.get("Method", ""), evf.get("Item", ""),
                    " | ".join(evf.get("Conditions", []))
                ] if p)
                out.append(f"{evf['Species']} → {m} ({cond})")
            for e in data.get("Evolutions", []):
                cond = " ".join(p for p in [
                    e.get("Method", ""), e.get("Item", ""),
                    " | ".join(e.get("Conditions", []))
                ] if p)
                out.append(f"{m} → {e['To']} ({cond})")
        result = []
        for line in out:
            if line not in seen:
                result.append(line)
                seen.add(line)
        return result

# ---------------------- Run ----------------------
if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = DexViewer()
    w.show()
    sys.exit(app.exec())
