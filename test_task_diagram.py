import unittest

from task_diagram import render, validate, _layers, _layout, _path, NODE_WIDTH, NODE_HEIGHT


class TaskDiagramTests(unittest.TestCase):
    def setUp(self):
        self.spec = {
            "title": "A & B",
            "nodes": [
                {"id": "read", "label": "Read <files>", "lane": "human", "human_step": True},
                {"id": "write", "label": "Write answer", "output": "draft"},
            ],
            "edges": [{"from": "read", "to": "write"}],
        }

    def test_renders_escaped_node_markup_and_controls(self):
        html = render(self.spec)
        self.assertIn('id="node-read" data-node-id="read"', html)
        self.assertIn('data-node-label="Read &lt;files&gt;"', html)
        self.assertIn("Read &lt;files&gt;", html)
        self.assertIn("lane: human · human step: True", html)
        self.assertIn('class="diagram-container"', html)
        self.assertIn("window.Archify.view", html)
        self.assertIn("zoomIn", html)
        self.assertIn("pointerdown", html)

    def test_default_layers_run_down_and_alternate_layers_run_right(self):
        nodes = self.spec['nodes'] + [{'id': 'check'}, {'id': 'confirm'}]
        edges = self.spec['edges'] + [
            {'from': 'read', 'to': 'check'},
            {'from': 'write', 'to': 'confirm'},
            {'from': 'check', 'to': 'confirm'},
            {'from': 'confirm', 'to': 'read', 'rework': True},
        ]
        layers, ranks = _layers(nodes, edges)
        self.assertEqual(ranks, {'read': 0, 'write': 1, 'check': 1, 'confirm': 2})
        _, _, vertical = _layout(layers, True)
        _, _, horizontal = _layout(layers, False)
        self.assertEqual(vertical['write'][1], vertical['check'][1])
        self.assertEqual(horizontal['write'][0], horizontal['check'][0])
        self.assertLess(vertical['read'][1], vertical['confirm'][1])
        self.assertLess(horizontal['read'][0], horizontal['confirm'][0])
        self.assertEqual(vertical['read'][0], vertical['confirm'][0])
        self.assertEqual(horizontal['read'][1], horizontal['confirm'][1])
        html = render({**self.spec, 'nodes': nodes, 'edges': edges})
        self.assertEqual(html.count('data-node-id="read"'), 1)
        self.assertIn('data-vertical-size=', html)
        self.assertIn('data-horizontal-size=', html)
        self.assertIn('class="edge rework" marker-end="url(#rework-arrow)"', html)

    def test_connectors_enter_the_leading_edge_in_both_layouts(self):
        source, target = (40, 40), (400, 300)
        self.assertTrue(_path(source, target, True).endswith(f'{400 + NODE_WIDTH / 2} 300'))
        self.assertTrue(_path(source, target, False).endswith(f'400 {300 + NODE_HEIGHT / 2}'))
        self.assertTrue(_path(target, source, True, 700).endswith(f'H {40 + NODE_WIDTH / 2} V 40'))
        self.assertTrue(_path(target, source, False, 700).endswith(f'V {40 + NODE_HEIGHT / 2} H 40'))
        self.assertIn(f'V {40 + NODE_HEIGHT + 14} H 700', _path(source, source, True, 700))

    def test_connector_metadata_small_markers_and_clearance(self):
        html = render(self.spec)
        self.assertIn('data-from="read" data-to="write"', html)
        self.assertIn('id="dependency-arrow" markerUnits="userSpaceOnUse"', html)
        self.assertIn('id="focus-arrow" markerUnits="userSpaceOnUse"', html)
        self.assertTrue(_path((40, 40), (400, 300), True, gap=5).endswith("520.0 295"))
        self.assertIn(" Q ", _path((400, 300), (40, 40), True, rail=710, gap=5))

    def test_single_step_renders_both_orientations_without_fake_edges(self):
        html = render({'nodes': [{'id': 'solo'}]})
        self.assertIn('id="node-solo"', html)
        self.assertNotIn('class="edge dependency"', html)
        self.assertIn('setOrientation', html)

    def test_rejects_missing_and_duplicate_ids(self):
        with self.assertRaisesRegex(ValueError, "node ids"):
            validate({"nodes": [{"label": "missing"}], "edges": []})
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate({"nodes": [{"id": "x"}, {"id": "x"}], "edges": []})

    def test_rejects_unknown_dependencies_and_cycles(self):
        with self.assertRaisesRegex(ValueError, "unknown node"):
            validate({"nodes": [{"id": "x"}], "edges": [{"from": "x", "to": "y"}]})
        cycle = {"nodes": [{"id": "x"}, {"id": "y"}], "edges": [{"from": "x", "to": "y"}, {"from": "y", "to": "x"}]}
        with self.assertRaisesRegex(ValueError, "cycle"):
            validate(cycle)
        cycle["edges"][1]["rework"] = True
        self.assertTrue(validate(cycle))

    def test_rejects_graph_over_limit(self):
        with self.assertRaisesRegex(ValueError, "60-node"):
            validate({"nodes": [{"id": str(i)} for i in range(61)], "edges": []})

    def test_enforces_titles_labels_ids_and_nonempty_graph(self):
        with self.assertRaisesRegex(ValueError, "at least one node"):
            validate({"nodes": [], "edges": []})
        for invalid in (
            {"nodes": [{"id": "Upper"}], "edges": []},
            {"nodes": [{"id": "ok", "label": " "}], "edges": []},
            {"nodes": [{"id": "ok", "label": "x" * 121}], "edges": []},
            {"title": "x" * 201, "nodes": [{"id": "ok"}], "edges": []},
            {"title": " ", "nodes": [{"id": "ok"}], "edges": []},
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    validate(invalid)

    def test_rejects_malformed_edges_and_non_boolean_rework(self):
        for edges in (
            [{"from": [], "to": "ok"}],
            [{"from": "ok", "to": "ok", "rework": "yes"}],
            [None],
        ):
            with self.subTest(edges=edges):
                with self.assertRaises(ValueError):
                    validate({"nodes": [{"id": "ok"}], "edges": edges})

    def test_render_is_byte_for_byte_deterministic(self):
        self.assertEqual(render(self.spec).encode(), render(self.spec).encode())


if __name__ == "__main__":
    unittest.main()
