import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("career_enrichment", Path(__file__).parents[1] / "scripts/enrich_career_catalog.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
reviewed_data_owner = module.reviewed_data_owner


def fixture():
    payload = {"source": "Cricbuzz", "source_player_id": "11226",
               "identity": {"name": "Wessly Madhevere", "full_name": "Wessly Nyasha Madhevere", "country": "Zimbabwe"}}
    players = {"alias": {"canonical_name": "Wesley Madhevere"}, "owner": {"canonical_name": "W Madhevere"}}
    sources = {"owner": {"Cricbuzz": {"11226"}}, "alias": {"Cricbuzz": {"11226"}}}
    return payload, players, sources


def test_empty_alias_reuses_verified_data_owner_without_rekeying_original_records():
    payload, players, sources = fixture()
    assert reviewed_data_owner("alias", payload, players, sources, {"owner"}) == "owner"


def test_data_bearing_namesakes_are_never_automatically_merged():
    payload, players, sources = fixture()
    assert reviewed_data_owner("alias", payload, players, sources, {"owner", "alias"}) == "alias"


def test_shared_source_id_does_not_override_conflicting_catalog_names():
    payload, players, sources = fixture()
    players["owner"]["canonical_name"] = "Craig Overton"
    assert reviewed_data_owner("alias", payload, players, sources, {"owner"}) == "alias"
