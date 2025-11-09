# remove_family_field.py
# ----------------------------------------------------------
# Removes the "Family" key from all entry.json files
# under /dex/, backing up originals first.
# ----------------------------------------------------------

import os, json, shutil, datetime

ROOT = r"C:\Users\MJB\PokedexAppWorkspace\UltDex 5.0 (Modular)"
DEX_DIR = os.path.join(ROOT, "dex")
BACKUP_DIR = os.path.join(
    ROOT,
    "_backup_remove_family",
    datetime.datetime.now().strftime("%Y%m%d-%H%M%S"),
)
os.makedirs(BACKUP_DIR, exist_ok=True)

count_fixed = 0
count_skipped = 0


def clean_entry(path):
    """Remove 'Family' key from entry.json if present."""
    global count_fixed, count_skipped
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"[WARN] Could not read {path}: {e}")
        count_skipped += 1
        return

    if "Family" in data:
        # Backup before modifying
        rel = os.path.relpath(path, DEX_DIR)
        backup_path = os.path.join(BACKUP_DIR, rel)
        os.makedirs(os.path.dirname(backup_path), exist_ok=True)
        shutil.copy2(path, backup_path)

        del data["Family"]
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            print(f"🧹 Removed 'Family' field: {rel}")
            count_fixed += 1
        except Exception as e:
            print(f"[ERROR] Failed to write {path}: {e}")
            count_skipped += 1
    else:
        count_skipped += 1


for root, _, files in os.walk(DEX_DIR):
    for file in files:
        if file.lower() == "entry.json":
            clean_entry(os.path.join(root, file))

print("\n✅ Cleanup complete!")
print(f"• Files cleaned: {count_fixed}")
print(f"• Unchanged/skipped: {count_skipped}")
print(f"• Backup stored in: {BACKUP_DIR}")
