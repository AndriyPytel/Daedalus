"""
What the gateway and the engine agree on about a scan: the name it travels under as an attachment, the prompt of the Run that imports it and the one list of `version` values the importer reads.

`room_names` is what the scans list shows of a scan: each label once, in the order the scan gives them.
"""
SCAN_NAME = "scan.json"
SCAN_PROMPT = "Import the scan"
VERSIONS = (2,)


def room_names(scan):
    return list(dict.fromkeys(section["label"] for room in scan["rooms"] for section in room["sections"]))
