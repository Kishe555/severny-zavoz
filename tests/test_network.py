import copy
import json
import tempfile
import unittest
from pathlib import Path

from map_server import as_geojson, load_network


class NetworkTests(unittest.TestCase):
    def test_geojson_uses_longitude_then_latitude_and_preserves_uncertainty(self):
        network = load_network()
        result = as_geojson(network)
        self.assertEqual(len(result["features"]), len(network["points"]) + len(network["routes"]))
        first = result["features"][0]
        self.assertEqual(first["geometry"]["coordinates"],
                         [network["points"][0]["lon"], network["points"][0]["lat"]])
        connections = [f for f in result["features"] if f["geometry"]["type"] == "LineString"]
        for connection in connections:
            self.assertFalse(connection["properties"]["ready_for_optimization"])
            self.assertIsNone(connection["properties"]["total_cost_rub"])
            self.assertEqual(connection["properties"]["geometry_kind"], "schematic_connection")
            self.assertIn("geometry_notice", connection["properties"])

    def assert_invalid(self, mutate):
        network = copy.deepcopy(load_network())
        mutate(network)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "network.json"
            path.write_text(json.dumps(network), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_network(path)

    def test_unknown_endpoint_is_rejected(self):
        self.assert_invalid(lambda n: n["routes"][0].update(destination="missing"))

    def test_unsourced_connection_is_rejected(self):
        self.assert_invalid(lambda n: n["routes"][0].update(source_ids=[]))

    def test_invalid_coordinate_is_rejected(self):
        self.assert_invalid(lambda n: n["points"][0].update(lat=100))

    def test_reference_network_cannot_claim_optimization_readiness(self):
        self.assert_invalid(lambda n: n["routes"][0].update(ready_for_optimization=True))

    def test_lena_tributaries_are_connected_to_the_input_hub(self):
        network = load_network()
        reached = {"ust_kut"}
        for _ in network["points"]:
            reached.update(r["destination"] for r in network["routes"]
                           if r["origin"] in reached and "lena" in r.get("basins", []))
        self.assertTrue({"nyurba", "vilyuysk", "khandyga", "sangar", "tiksi"} <= reached)
        self.assertTrue(all(p.get("coordinate_source") for p in network["points"]))

    def test_unknown_basin_is_rejected(self):
        self.assert_invalid(lambda n: n["routes"][0].update(basins=["missing"]))


if __name__ == "__main__":
    unittest.main()
