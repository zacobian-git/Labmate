import unittest
from app.rbac import (
    P, PERMISSION_META, PERMISSION_LABELS, PERMISSION_GROUPS,
    ROLE_PERMISSIONS, ROLE_LABELS, ROLE_DESCRIPTIONS, ROLE_PRESETS,
    ACTION_TYPES, ASSIGNABLE_ROLES, _all_perm_strings,
)

class TestRBACStructure(unittest.TestCase):
    def test_permission_meta_coverage(self):
        """All defined permissions in P must have metadata entries."""
        all_perms = _all_perm_strings()
        self.assertGreater(len(all_perms), 30)

        for perm in all_perms:
            self.assertIn(perm, PERMISSION_META, f"Missing metadata for {perm}")
            meta = PERMISSION_META[perm]
            self.assertIn("label", meta)
            self.assertIn("description", meta)
            self.assertIn("type", meta)
            self.assertIn(meta["type"], ACTION_TYPES, f"Invalid action type for {perm}: {meta['type']}")

    def test_assignable_roles(self):
        """Assignable roles must have labels, descriptions, and defaults."""
        for role in ASSIGNABLE_ROLES:
            self.assertIn(role, ROLE_LABELS)
            self.assertIn(role, ROLE_DESCRIPTIONS)
            self.assertIn(role, ROLE_PERMISSIONS)

    def test_presets(self):
        """Presets must be defined and valid."""
        for preset_name, pdata in ROLE_PRESETS.items():
            self.assertIn("label", pdata)
            self.assertIn("description", pdata)

    def test_permission_groups(self):
        """All permissions in groups must be valid permissions."""
        all_perms = _all_perm_strings()
        for group_name, perms in PERMISSION_GROUPS.items():
            for perm in perms:
                self.assertIn(perm, all_perms, f"Unknown permission {perm} in group {group_name}")

if __name__ == '__main__':
    unittest.main()
