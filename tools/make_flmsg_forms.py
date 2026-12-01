"""Write s2_watch/data/flmsg_forms.json: the fields of the newest version of each FLMSG custom
form in a folder (default ~/.nbems/CUSTOM; its Archive subfolder of old versions is skipped).

    python3 tools/make_flmsg_forms.py [folder]
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s2_watch.flmsg_forms import CUSTOM_FOLDER, DATA, _to_json, newest, read_folder  # noqa: E402


def main() -> None:
    folder = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else CUSTOM_FOLDER
    chosen = newest(read_folder(folder))
    records = [_to_json(definition) for _family, definition in sorted(chosen.items())]
    DATA.write_text(json.dumps(records, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for definition in sorted(chosen.values(), key=lambda item: item.family):
        print(f"{definition.file}: {len(definition.fields)} fields")


if __name__ == "__main__":
    main()
