"""
Settings -> WhatsApp Setup (TeSePr Admin only): a list of WhatsApp setups (Product, MapId, folders).

  Add        -> new setup in the list (not used yet)
  Open + Save -> saves it AND makes it the one WhatsApp Sender (WaaS) uses ("In use")

WhatsApp Sender keeps reading the wa.* keys in settings_options (WhatsApp\\config.py apply_settings),
so "In use" = that setup's values copied into wa.product / wa.map_id / wa.bp_folder / wa.drive_folder.
Client companies keep their own WhatsApp Setup on the Client page (clients.py, WaSetup) - not this list.
"""
import automation

_READY = [False]

TABLE = """CREATE TABLE IF NOT EXISTS settings_wa_setups (
    Id          INT AUTO_INCREMENT PRIMARY KEY,
    Name        VARCHAR(80)  NOT NULL,
    Product     VARCHAR(100) NOT NULL DEFAULT '',
    MapId       VARCHAR(40)  NOT NULL DEFAULT '',
    BpFolder    VARCHAR(300) NOT NULL DEFAULT '',
    DriveFolder VARCHAR(300) NOT NULL DEFAULT '',
    InUse       TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '1 = WhatsApp Sender uses this one',
    CreatedAt   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UpdatedAt   DATETIME     NULL,
    UpdatedBy   VARCHAR(40)  NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""


def _defaults() -> dict:
    """WhatsApp app's built-in values (used when a field is left empty)."""
    try:
        cfg = automation._cfg()
        d, drive = cfg.ENV_DEFAULTS, cfg.get_gdrive_local_folders()
        return {"product": d["product"], "map_id": d["map_id"], "bp_folder": d["bp_folder"],
                "drive_folder": drive[0] if drive else ""}
    except Exception:  # noqa: BLE001
        return {"product": "", "map_id": "", "bp_folder": "", "drive_folder": ""}


def _setup() -> None:
    if _READY[0]:
        return
    automation.run(TABLE)
    if not automation.run("SELECT 1 AS x FROM settings_wa_setups LIMIT 1", fetch=True):
        # first time: today's WhatsApp Setup becomes setup no. 1, In use
        v, d = automation.settings(max_age=0), _defaults()

        def get(k):
            return str(v.get("wa." + k) or "").strip() or d[k]
        automation.run("INSERT INTO settings_wa_setups (Name, Product, MapId, BpFolder, DriveFolder, InUse) "
                       "VALUES (?, ?, ?, ?, ?, 1)",
                       ("Default", get("product"), get("map_id"), get("bp_folder"), get("drive_folder")))
    _READY[0] = True


def _row(r: dict) -> dict:
    return {"id": r["Id"], "name": r["Name"], "product": r["Product"], "map_id": r["MapId"],
            "bp_folder": r["BpFolder"], "drive_folder": r["DriveFolder"], "in_use": bool(r["InUse"]),
            "updated": r["UpdatedAt"].strftime("%Y-%m-%dT%H:%M:%S") if hasattr(r.get("UpdatedAt"), "strftime") else ""}


def all_setups() -> list:
    _setup()
    return [_row(r) for r in automation.run("SELECT * FROM settings_wa_setups ORDER BY Id", fetch=True)]


def users() -> list:
    """Who uses the In use setup: TeSePr itself + every client with no WhatsApp Setup of its own (Client page).
    A client with only some fields of its own uses the rest from here (note says which)."""
    import clients
    import company
    out = [{"id": company.ORG, "name": "TeSePr", "note": ""}]
    names = {"wa.product": "Product", "wa.map_id": "MapId", "wa.bp_folder": "Boarding Pass Folder",
             "wa.drive_folder": "Google Drive Folder"}
    try:
        clients._setup()
        rows = automation.run("SELECT ClientId, CompanyName, WaSetup FROM settings_clients ORDER BY CompanyName", fetch=True)
    except Exception:  # noqa: BLE001
        rows = []
    for r in rows:
        own = clients._wa(r.get("WaSetup")) or {}
        common = [names[k] for k in clients.WA_KEYS if k not in own]
        if not common:
            continue   # all its own -> does not use this list
        out.append({"id": r["ClientId"], "name": r.get("CompanyName") or r["ClientId"],
                    "note": "" if len(common) == len(names) else "only " + ", ".join(common)})
    return out


def _common() -> dict:
    """Values of the In use setup (what a company without its own setup gets)."""
    for x in all_setups():
        if x["in_use"]:
            return {"name": x["name"], "product": x["product"], "map_id": x["map_id"],
                    "bp_folder": x["bp_folder"], "drive_folder": x["drive_folder"]}
    return dict(_defaults(), name="")


def companies() -> list:
    """Every company's WhatsApp Setup (record of the Client page 'WhatsApp Setup' of each client).
    source: 'own' = all fields its own, 'part' = some own + rest from TeSePr's In use setup, 'common' = TeSePr's In use setup."""
    import clients
    import company
    common = _common()
    keys = (("wa.product", "product"), ("wa.map_id", "map_id"), ("wa.bp_folder", "bp_folder"), ("wa.drive_folder", "drive_folder"))
    out = [dict({k: common[k] for _, k in keys}, id=0, client_id=company.ORG, name="TeSePr", source="common",
                own={}, setup=common["name"], org=True)]
    clients._setup()
    for r in automation.run("SELECT Id, ClientId, CompanyName, WaSetup FROM settings_clients ORDER BY CompanyName", fetch=True):
        own = clients._wa(r.get("WaSetup")) or {}
        row = {k: own.get(wk) or common[k] for wk, k in keys}
        n = sum(1 for wk, _ in keys if own.get(wk))
        row.update(id=r["Id"], client_id=r["ClientId"], name=r.get("CompanyName") or r["ClientId"],
                   source="own" if n == len(keys) else "part" if n else "common",
                   own={k: own.get(wk, "") for wk, k in keys}, setup=common["name"], org=False)
        out.append(row)
    return out


def save_company(d: dict, user: str = "") -> dict:
    """Company row -> Save: that client's own WhatsApp Setup (same as Client page > WhatsApp Setup > Apply).
    Empty fields = TeSePr's In use setup. All empty = no setup of its own."""
    import clients
    row_id = int(d.get("id") or 0)
    if not row_id:
        raise ValueError("TeSePr uses the In use setup above. Open a setup there and press Save.")
    w = {"wa.product": str(d.get("product") or "").strip(), "wa.map_id": str(d.get("map_id") or "").strip(),
         "wa.bp_folder": str(d.get("bp_folder") or "").strip(), "wa.drive_folder": str(d.get("drive_folder") or "").strip()}
    value = clients.set_wa(row_id, w if any(w.values()) else None)
    cid = automation.run("SELECT ClientId FROM settings_clients WHERE Id = ?", (row_id,), fetch=True)[0]["ClientId"]
    automation.log("settings", user, "Company WhatsApp Setup Saved" if value else "Company WhatsApp Setup Removed",
                   f"{cid} - Product: {w['wa.product'] or '(TeSePr)'}, MapId: {w['wa.map_id'] or '(TeSePr)'}")
    return {"ok": True, "own": bool(value)}


def _check(d: dict) -> dict:
    """Form -> clean values. Raises ValueError with the reason."""
    import clients
    name = str(d.get("name") or "").strip()
    if not name:
        raise ValueError("Name is needed (e.g. Travrays India).")
    if len(name) > 80:
        raise ValueError("Name: at most 80 characters.")
    w = {"wa.product": str(d.get("product") or "").strip(), "wa.map_id": str(d.get("map_id") or "").strip(),
         "wa.bp_folder": str(d.get("bp_folder") or "").strip(), "wa.drive_folder": str(d.get("drive_folder") or "").strip()}
    if not w["wa.product"]:
        raise ValueError("Default Product is needed.")
    if not w["wa.map_id"]:
        raise ValueError("Default MapId is needed.")
    clients.check_wa(w)   # MapId numbers only, Drive folder exists, Boarding Pass folder can be made
    for k, label in (("wa.product", "Default Product"), ("wa.map_id", "Default MapId"),
                     ("wa.bp_folder", "Boarding Pass Folder"), ("wa.drive_folder", "Google Drive Folder")):
        if len(w[k]) > 100:   # settings_options.SettingValue is VARCHAR(100)
            raise ValueError(f"{label}: at most 100 characters.")
    return {"name": name, "product": w["wa.product"], "map_id": w["wa.map_id"],
            "bp_folder": w["wa.bp_folder"], "drive_folder": w["wa.drive_folder"]}


def _use(row_id: int, v: dict, user: str) -> None:
    """Make this setup the one WhatsApp Sender uses."""
    automation.run("UPDATE settings_wa_setups SET InUse = (Id = ?)", (row_id,))
    automation.save_settings({"wa.product": v["product"], "wa.map_id": v["map_id"],
                              "wa.bp_folder": v["bp_folder"], "wa.drive_folder": v["drive_folder"]}, user)
    try:   # WhatsApp app reads the new values at once (same process only; other app re-reads within 3 s)
        automation._cfg().apply_settings(force=True)
    except Exception:  # noqa: BLE001
        pass


def save(d: dict, user: str = "") -> dict:
    """Add (id empty): new setup, not used yet (unless it is the only one).
    Save on an existing one (id): saves it and makes it In use."""
    _setup()
    v = _check(d)
    row_id = int(d.get("id") or 0)
    if row_id:
        if not automation.run("SELECT 1 AS x FROM settings_wa_setups WHERE Id = ?", (row_id,), fetch=True):
            raise ValueError("This WhatsApp Setup was not found (deleted?). Reload the page.")
        automation.run("UPDATE settings_wa_setups SET Name = ?, Product = ?, MapId = ?, BpFolder = ?, DriveFolder = ?, "
                       "UpdatedAt = NOW(), UpdatedBy = ? WHERE Id = ?",
                       (v["name"], v["product"], v["map_id"], v["bp_folder"], v["drive_folder"], user[:40], row_id))
        _use(row_id, v, user)
        automation.log("settings", user, "WhatsApp Setup In Use", f"{v['name']} - Product: {v['product']}, MapId: {v['map_id']}")
        return {"ok": True, "id": row_id, "in_use": True}
    automation.run("INSERT INTO settings_wa_setups (Name, Product, MapId, BpFolder, DriveFolder, UpdatedAt, UpdatedBy) "
                   "VALUES (?, ?, ?, ?, ?, NOW(), ?)",
                   (v["name"], v["product"], v["map_id"], v["bp_folder"], v["drive_folder"], user[:40]))
    row_id = automation.run("SELECT MAX(Id) AS id FROM settings_wa_setups", fetch=True)[0]["id"]
    first = not automation.run("SELECT 1 AS x FROM settings_wa_setups WHERE InUse = 1", fetch=True)
    if first:
        _use(row_id, v, user)
    automation.log("settings", user, "WhatsApp Setup Added", f"{v['name']} - Product: {v['product']}, MapId: {v['map_id']}")
    return {"ok": True, "id": row_id, "in_use": first}


def delete(row_id: int, user: str = "") -> str:
    _setup()
    rows = automation.run("SELECT Name, InUse FROM settings_wa_setups WHERE Id = ?", (int(row_id),), fetch=True)
    if not rows:
        raise ValueError("This WhatsApp Setup was not found (already deleted?). Reload the page.")
    if rows[0]["InUse"]:
        raise ValueError("This setup is In use by WhatsApp Sender. Open another setup and press Save first, then delete this one.")
    automation.run("DELETE FROM settings_wa_setups WHERE Id = ?", (int(row_id),))
    automation.log("settings", user, "WhatsApp Setup Deleted", rows[0]["Name"])
    return rows[0]["Name"]


def sync_in_use(new: dict, user: str = "") -> None:
    """Old single WhatsApp Setup form (PC page) saved wa.* -> keep the In use setup the same."""
    try:
        _setup()
        automation.run("UPDATE settings_wa_setups SET Product = ?, MapId = ?, BpFolder = ?, DriveFolder = ?, "
                       "UpdatedAt = NOW(), UpdatedBy = ? WHERE InUse = 1",
                       (new.get("wa.product", ""), new.get("wa.map_id", ""), new.get("wa.bp_folder", ""),
                        new.get("wa.drive_folder", ""), user[:40]))
    except Exception as e:  # noqa: BLE001
        print(f"WhatsApp Setup list not updated: {e}")


def init(app) -> None:
    from flask import jsonify, request, session

    def _user():
        return session.get("user", "")

    @app.get("/settings/wa-setups/data")
    def wa_setups_data():
        try:
            return jsonify(setups=all_setups(), defaults=_defaults(), used_by=users(), companies=companies())
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Could not read the WhatsApp setups ({e})."), 500

    @app.post("/settings/wa-setups/save")
    def wa_setups_save():
        try:
            return jsonify(save(request.get_json(silent=True) or {}, _user()))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Not saved ({e})."), 500

    @app.post("/settings/wa-setups/company")
    def wa_setups_company():
        try:
            return jsonify(save_company(request.get_json(silent=True) or {}, _user()))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Not saved ({e})."), 500

    @app.post("/settings/wa-setups/delete")
    def wa_setups_delete():
        try:
            d = request.get_json(silent=True) or {}
            return jsonify(ok=True, name=delete(int(d.get("id") or 0), _user()))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except Exception as e:  # noqa: BLE001
            return jsonify(error=f"Not deleted ({e})."), 500
