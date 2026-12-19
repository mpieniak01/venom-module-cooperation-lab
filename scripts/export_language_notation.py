"""Offline SAL W1 replay manifest. No credentials, network or answer key."""

import json

from venom_module_cooperation_lab.language.manifest import manifest

if __name__ == "__main__":
    print(json.dumps(manifest(), ensure_ascii=False, indent=2))
