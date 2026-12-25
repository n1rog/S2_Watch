"""Write s2_watch/data/flmsg_forms.json: the fields of every version of each FLMSG custom form
in a folder and its Archive subfolder (default ~/.nbems/CUSTOM). Stations send with old and new
versions side by side, and each message is read with the version it names.

    python3 tools/make_flmsg_forms.py [folder]
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s2_watch.flmsg_forms import CUSTOM_FOLDER, DATA, _to_json, by_family, read_folder  # noqa: E402


def main() -> None:
    folder = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else CUSTOM_FOLDER
    families = by_family(read_folder(folder))
    chosen = [definition for _family, found in sorted(families.items()) for definition in found]
    records = [_to_json(definition) for definition in chosen]
    DATA.write_text(json.dumps(records, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for definition in chosen:
        print(f"{definition.file}: {len(definition.fields)} fields")


if __name__ == "__main__":
    main()
