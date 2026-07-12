#!/usr/bin/env python
import os
import sys

if __name__ == "__main__":
    # allow running against the in-repo package without installing it
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "demo.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)
