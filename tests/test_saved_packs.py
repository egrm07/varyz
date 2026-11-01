"""Rule packs other people sent are saved locally and follow the access that pays for them."""

import json
import time

import httpx


def saved_pack(where, pack_id, **extra):
    where.mkdir(parents=True, exist_ok=True)
    (where / (pack_id + ".json")).write_text(json.dumps({
        "pack_id": pack_id, "creator": "egor", "from": "Egor", "name": "design",
        "title": "My design rules", "say": "use Egor's design pack", "updated": 1.0,
        "policy": "secondary", "rules": [{"rule": "Include a favicon."}], **extra,
    }), encoding="utf-8")
    return where / (pack_id + ".json")


def test_a_saved_paid_pack_ends_with_its_client_plan_even_offline(monkeypatch, tmp_path):
    from varyz.cloud import collaboration, shared_packs

    collaboration._briefs.clear()
    collaboration._follows.clear()
    monkeypatch.setattr(shared_packs, "folder", lambda _: tmp_path)
    monkeypatch.setattr(collaboration, "_account", lambda _: ("pack-paid-test", "account"))

    def down(*_, **__):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(collaboration, "call", down)
    paid = saved_pack(tmp_path, "p" * 32, paid_until=time.time() + 3600)
    assert collaboration.followed_brief(None, "use Egor design for the site")["packs"]
    paid.write_text(paid.read_text("utf-8").replace('"paid_until": ', '"paid_until": -'), "utf-8")
    collaboration._follows.clear()
    assert collaboration.followed_brief(None, "use Egor design for the site") is None
    assert not paid.exists()
    # An unreadable end date counts as ended; a pack sent for free never ends.
    broken = saved_pack(tmp_path, "b" * 32, paid_until="soon")
    free = saved_pack(tmp_path, "f" * 32)
    assert shared_packs.brief(tmp_path, "use Egor design")["packs"][0]["pack_id"] == "f" * 32
    assert not broken.exists() and free.exists()
    collaboration._briefs.clear()
    collaboration._follows.clear()


def test_saved_packs_follow_every_pack_cloud_lists(monkeypatch, tmp_path):
    from varyz.cloud import shared_packs

    monkeypatch.setattr(shared_packs, "folder", lambda _: tmp_path)
    kept, dropped = saved_pack(tmp_path, "k" * 32), saved_pack(tmp_path, "d" * 32)
    renewed = saved_pack(tmp_path, "r" * 32, paid_until=100.0)
    # More packs than a briefing lists: received_ids still names every one.
    received = [{"pack_id": f"{n:032d}", "updated": 1.0} for n in range(25)]
    received.append({"pack_id": "r" * 32, "updated": 1.0, "paid_until": 9e9})
    value = {"following": [], "received": received[:20] + received[-1:],
             "received_ids": [entry["pack_id"] for entry in received] + ["k" * 32]}
    shared_packs.keep(tmp_path, value, None)
    assert "received_ids" not in value  # Never reaches the agent.
    assert kept.exists() and not dropped.exists()
    assert json.loads(renewed.read_text("utf-8"))["paid_until"] == 9e9
    # The same pack later sent for free loses its end date.
    shared_packs.keep(tmp_path, {"received": [{"pack_id": "r" * 32, "updated": 1.0}],
                                 "received_ids": ["r" * 32]}, None)
    assert "paid_until" not in json.loads(renewed.read_text("utf-8"))
    assert not kept.exists()
    # An older Cloud without received_ids and a full summary deletes nothing.
    again = saved_pack(tmp_path, "a" * 32)
    shared_packs.keep(tmp_path, {"received": received[:20]}, None)
    assert again.exists()


def test_disconnect_forgets_every_saved_pack(monkeypatch, tmp_path):
    from varyz.cloud import shared_packs

    where = tmp_path / "packs"
    monkeypatch.setattr(shared_packs, "folder", lambda _: where)
    assert shared_packs.forget(tmp_path) == 0
    saved_pack(where, "a" * 32)
    saved_pack(where, "b" * 32, paid_until=9e9)
    (where / "partial.tmp").write_text("{", encoding="utf-8")
    assert shared_packs.forget(tmp_path) == 2
    assert not where.exists()


def test_client_plan_without_cloud_is_said_once_and_kept_out_of_briefings(tmp_path):
    # A client plan is the plan as sold, not an expired one: no "stopped working".
    from varyz.cloud import local_access
    from varyz.cloud.access import account_access

    access = account_access({"status": "inactive", "client_plan": "plan_1"})
    assert access["reason"] == "client_plan_only" and access["active"] is False
    assert "stopped working" not in access["message"]
    assert access["message"] == "Your client plan is active: your AI uses your expert's rules."
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    config.with_name("config.cloud-sync.json").write_text(json.dumps(
        {"url": "https://cloud.example.test", "account_id": "owner", "records": {}}),
        encoding="utf-8")
    local_access.observe(config, access)
    assert local_access.read(config)["access"]["reason"] == "client_plan_only"
    assert local_access.briefing_notice(config) is None
