"""The roadmap row of an issue is updated in that issue's own pull request (#634)."""

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def flat(path: str) -> str:
    return " ".join((ROOT / path).read_text(encoding="utf-8").split())


class RoadmapInPullRequestTests(unittest.TestCase):
    def test_agents_states_one_pull_request_per_issue(self) -> None:
        agents = flat("AGENTS.md")
        raw = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        rule = raw.split("The roadmap update for an issue", 1)[1].split("\n", 1)[0]

        self.assertIn("goes in the pull request that works on or closes that issue", rule)
        self.assertIn("every section of `docs/ROADMAP_V2.md` that lists it", rule)
        self.assertIn("One issue never gets a second pull request only to update the roadmap", rule)
        self.assertIn("with no pull request of its own, may be recorded in a documentation-only roadmap pull request", agents)
        self.assertNotIn("never as a later follow-up", agents)

    def test_every_restatement_agrees_with_agents(self) -> None:
        index = flat("docs/README.md")
        self.assertIn("The pull request that works on or closes an issue updates that issue's roadmap entries", index)
        self.assertIn("no issue needs a second pull request only for the roadmap", index)

        skills = flat("docs/skills.md")
        self.assertIn("A work item never needs a second pull request only to update the roadmap", skills)
        self.assertNotRegex(skills, r"roadmap[^.]*later follow-up")

    def test_cc_implement_issue_updates_the_roadmap_in_the_cycle_pull_request(self) -> None:
        skill = flat("skills/cc-implement-issue/SKILL.md")
        step = skill.split("update the work item's entries in the same change request", 1)[1]
        step = step.split("7. Run the narrowest", 1)[0]

        self.assertIn("its row in the milestone table and every other section that lists it", step)
        self.assertIn("Never leave that update to a separate roadmap change request for the same work item", step)
        self.assertIn("A repository without such a roadmap needs no step", step)

        docs = flat("docs/skills.md")
        owned = docs.split("- **Roadmap row:**", 1)[1].split("- **Statuses:**", 1)[0]
        self.assertIn("the cycle's own pull request updates the work item's entries", owned)
        self.assertIn("every other section that lists it", owned)

    def test_the_roadmap_row_of_this_issue_matches_the_dropped_design(self) -> None:
        roadmap = (ROOT / "docs" / "ROADMAP_V2.md").read_text(encoding="utf-8")
        row = re.search(r"#634 \(P0, urgent, [^)]*\)", roadmap)

        if row is None:
            self.fail("the roadmap has no #634 entry")
        self.assertNotIn("source of truth", row.group(0))
        self.assertIn("update the roadmap in the pull request that works on or closes the issue", row.group(0))


if __name__ == "__main__":
    unittest.main()
