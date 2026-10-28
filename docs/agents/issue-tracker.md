# Issue tracker: GitHub

Issues and specs live in GitHub Issues.
Repository: LonelyHerbivore/halcon-mcp.
Use the gh CLI from this clone.

## Conventions

- Create: gh issue create --title "..." --body "..."
- Read: gh issue view <number> --json number,title,body,labels,comments
- List: gh issue list --state open --json number,title,body,labels
- Comment: gh issue comment <number> --body "..."
- Label: gh issue edit <number> --add-label "..."
- Close: gh issue close <number> --comment "..."
- Link child tickets with "Part of #<parent>".
- Record dependencies with "Blocked by: #<number>".

## Skill instructions

"Publish to the issue tracker" means create a GitHub issue.
"Fetch the relevant ticket" means read the GitHub issue.
External writes follow the user's authorization for the active task.

## Triage labels

- `ready-for-agent`: Specification prepared for agent implementation; execution timing follows the issue's scheduling instructions.
- `/to-spec` applies this label directly after publishing the specification.

## Pull requests as a triage surface

**PRs as a request surface: no.**
