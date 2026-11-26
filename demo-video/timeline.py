"""The edit: which part of each filmed shot is used, where the camera looks, and when each caption shows.

Camera keyframes: (time, target, zoom)
  time   shot seconds | "@mark±s" (when that mark was taken) | "end" / "end-s"
  target "full" | mark key (its centre) | (mark, fx, fy) a point inside the mark's box | (x, y) in CSS px
  zoom   1 = the whole 1600x900 browser view; 2 = half the width; "fit" = frame the mark
Caption track: ((segment id, start), (segment id, end), caption key)
"""

TIMELINE = [
    {"id": "title", "kind": "card", "dur": 4.6,
     "layers": [("title_logo.png", 0.35, 40), ("title_name.png", 1.0, 26), ("title_sub.png", 1.55, 18), ("title_note.png", 2.2, 0)]},

    {"id": "login", "kind": "shot", "shot": "login", "xfade": 0.9,
     "cam": [(0, "full", 1.0), (1.3, (820, 450), 1.05), ("@user-0.2", ("form", 0.5, 0.42), 1.55), ("end", ("form", 0.5, 0.5), 1.62)]},

    {"id": "home", "kind": "shot", "shot": "dashboard", "xfade": 0.5,
     "cam": [(0, "full", 1.0), (2.6, ("hero", 0.62, 0.5), 1.16), (3.1, "full", 1.0), ("end", "full", 1.03)]},

    {"id": "nav", "kind": "shot", "shot": "nav", "xfade": 0.45,
     "cam": [(0, "full", 1.0), (0.55, ("nav_items", 0.0, 0.0), 1.9), ("@quick-0.1", ("nav_items", 0.0, 0.0), 1.9),
             ("@quick+0.6", ("quick", 0.2, 3.5), 1.75), ("end", ("quick", 0.2, 3.5), 1.8)]},

    {"id": "chooser", "kind": "shot", "shot": "chooser", "xfade": 0.45,
     "cam": [(0, "full", 1.0), (1.2, "cards", 1.22), ("end-0.4", "ext_card", 1.75), ("end", "ext_card", 1.8)]},

    {"id": "form_code", "kind": "shot", "shot": "form", "xfade": 0.45,
     "cam": [(0, "full", 1.0), (0.8, ("title", 0.78, 0.5), 1.7), ("@registry-0.5", ("title", 0.78, 0.5), 1.7),
             ("@registry+0.4", ("registry", 0.5, 2.6), 1.45), ("@dropdown-0.9", ("registry", 0.5, 2.6), 1.45),
             ("@dropdown-0.2", ("dropdown", 0.5, 0.42), 1.45), ("@code-0.5", ("dropdown", 0.5, 0.42), 1.45),
             ("@code+0.3", ("code_note", 0.893, 0.5), 2.6), ("@code+2.1", ("code_note", 0.893, 0.5), 2.75),
             ("@recipient+0.4", ("recipient", 0.75, 0.5), 1.6), ("@body-0.3", ("recipient", 0.75, 0.5), 1.6),
             ("@body+0.6", ("body", 0.72, 0.6), 1.55), ("@save-0.6", ("body", 0.72, 0.6), 1.55),
             ("@save+0.3", "save", 1.6), ("end", "save", 1.65)]},

    {"id": "issued", "kind": "shot", "shot": "issued", "xfade": 0.5,
     "cam": [(0, "full", 1.0), (1.3, ("number", 0.75, 0.5), 1.4), ("end", ("number", 0.75, 0.5), 1.45)]},

    {"id": "viewer", "kind": "shot", "shot": "letter", "xfade": 0.45,
     "cam": [(0, "full", 1.0), (1.4, ("viewer", 0.5, 0.3), 1.35), ("end", ("viewer", 0.5, 0.25), 1.5)]},

    {"id": "inside", "kind": "letter", "dur": 4.8, "xfade": 0.7, "push_from": 0.5, "push_dur": 3.0},

    {"id": "cover", "kind": "shot", "shot": "cover", "xfade": 0.7,
     "cam": [(0, "full", 1.0), (1.0, ("sheet", 0.5, 0.33), 1.5), ("@codes-0.9", ("sheet", 0.5, 0.33), 1.5),
             ("@codes+0.2", "codes", 1.9), ("end", "codes", 2.0)]},

    {"id": "scan", "kind": "shot", "shot": "cover", "a": "end-0.01", "dur": 4.0, "xfade": 0.0, "cursor": False,
     "fx": "scan", "scan_from": 0.8, "read_at": 2.2,
     "cam": [(0, "codes", 2.0), (0.7, "qr", 2.6), ("end", "qr", 2.5)]},

    {"id": "search", "kind": "shot", "shot": "search", "xfade": 0.55,
     "cam": [(0, "full", 1.0), (0.5, ("search", 0.5, 2.5), 1.9), ("@results+0.2", ("results", 0.5, 0.4), 1.7),
             ("end-1.3", ("results", 0.5, 0.4), 1.7), ("end", "full", 1.0)]},

    {"id": "approvals", "kind": "shot", "shot": "approvals", "xfade": 0.5,
     "cam": [(0, "full", 1.0), ("@item+0.3", "item", 1.12), ("@dialog-0.1", "item", 1.12), ("@dialog+0.3", "dialog", 1.6),
             ("@decided-0.5", "dialog", 1.6), ("@decided+0.2", "decided", 1.12), ("end", "decided", 1.15)]},

    {"id": "org", "kind": "shot", "shot": "org", "xfade": 0.55,
     "cam": [(0, "full", 1.0), ("@chart", "full", 1.0), ("end", "chart", 1.12)]},

    {"id": "reports", "kind": "shot", "shot": "reports", "xfade": 0.55,
     "cam": [(0, "full", 1.0), (1.4, ("tabs", 0.6, 1.5), 1.3), ("@export+0.4", ("tabs", 0.6, 1.5), 1.3),
             ("end-1.8", "full", 1.0), ("end", "full", 1.02)]},

    {"id": "english", "kind": "shot", "shot": "english", "xfade": 0.5,
     "cam": [(0, "full", 1.0), ("@lang", ("lang", 0.5, 0.5), 1.6), ("@lang+1.2", ("lang", 0.5, 0.5), 1.6), ("end-0.6", "full", 1.0), ("end", "full", 1.0)]},

    {"id": "end", "kind": "card", "dur": 5.4, "xfade": 0.9,
     "layers": [("end_logo.png", 0.3, 36), ("end_line.png", 1.0, 22), ("end_sub.png", 1.6, 14)]},
]

CAPTION_TRACK = [
    (("login", 0.7), ("login", "end"), "login"),
    (("home", 0.6), ("home", "end"), "home"),
    (("nav", 0.4), ("nav", "end"), "nav"),
    (("chooser", 0.4), ("chooser", "end"), "chooser"),
    (("form_code", 0.5), ("form_code", "@registry-0.2"), "form"),
    (("form_code", "@registry-0.2"), ("form_code", "@code+0.1"), "registry"),
    (("form_code", "@code+0.1"), ("form_code", "@recipient-0.1"), "code"),
    (("form_code", "@recipient-0.1"), ("form_code", "end"), "body"),
    (("issued", 0.4), ("viewer", 0.0), "issued"),
    (("viewer", 0.3), ("inside", 4.6), "inside"),
    (("cover", 0.4), ("cover", "@codes-0.3"), "cover", "top"),
    (("cover", "@codes-0.3"), ("scan", 0.4), "codes"),
    (("scan", 0.4), ("scan", 3.9), "scan"),
    (("search", 0.3), ("search", "end"), "search"),
    (("approvals", 0.4), ("approvals", "@decided-0.6"), "approvals"),
    (("approvals", "@decided-0.6"), ("approvals", "end"), "approved"),
    (("org", 0.4), ("org", "end"), "org"),
    (("reports", 0.4), ("reports", "end"), "reports"),
    (("english", 0.4), ("english", "end"), "english"),
]
