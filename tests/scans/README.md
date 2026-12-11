# Real RoomPlan scans

`tykha-2026-12-11.json`: flat Tykha, the owner's flat, which is also measured with a laser for the accuracy check. Scanned 2026-12-11 on an iPhone 15 Pro with the Daedalus Scan dev build, five rooms one after another, merged by `StructureBuilder`. Taken from the app container through Xcode, never sent. `rooms[].coreModel` (an opaque base64 blob) is removed; everything else is the app's JSON as written.

`tykha-2026-12-11-one-pass.json`: the same flat, same day and device, scanned in one pass without Next room, so `rooms` holds one entry with four sections. `rooms[].coreModel` is removed the same way.

`tykha-2026-12-11-app-one-pass.json`: the same flat scanned later that day with the one-pass app (no Next room). One wall by the vent shaft between living room and bedroom comes out about 26 degrees off the axes, a scan artefact the importer has to survive.
