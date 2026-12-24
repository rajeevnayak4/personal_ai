#!/usr/bin/env bash
# Runs every automated check: backend tests, frontend typecheck + tests, Electron smoke test.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
echo "==> Backend tests";  (cd "$ROOT/backend" && uv run pytest -q)
echo "==> Typecheck";      (cd "$ROOT/desktop" && npm run --silent typecheck)
echo "==> Frontend tests"; (cd "$ROOT/desktop" && npx vitest run)
echo "==> Electron smoke test (isolated temp data dir)"
TMP="$(mktemp -d)"
CHAT=""
RECALL=""
# With Ollama and a model installed, also hold a real conversation through the UI, check that a
# fact from it is learned (as unconfirmed), confirm it, and ask about it in a new conversation.
# The fact is made up and lives only in the temporary data folder.
if [ -x "$HOME/.local/share/ollama/ollama" ] || command -v ollama >/dev/null; then
  CHAT="I've just started learning the cello. Give me one short tip for practising."
  RECALL="Which instrument am I learning? Answer in one sentence."
  # Knowledge Base + Documents: a made-up 4-page tenancy PDF, a question about it, and a cover letter
  # written from made-up facts, exported to PDF.
  (cd "$ROOT/backend" && PYTHONPATH=. uv run python -c "
from tests.docs import make_pdf
pages = ['Residential Tenancy Agreement. Landlord: Harbour Lane Properties Limited. Address: 14 Example Street, Hamilton. The tenancy starts on 1 February 2027.',
         'Rent and bond. Rent is 520 dollars per week, paid fortnightly in advance. The bond is four weeks rent (2080 dollars).',
         'Ending the tenancy. The tenant must give at least 28 days written notice to end the tenancy. The landlord must give at least 90 days written notice.',
         'Pets and smoking. Pets may be kept only with the landlord written consent. Smoking is not allowed inside.']
open('$TMP/Tenancy agreement.pdf', 'wb').write(make_pdf(pages))")
  export PAI_SMOKE_KB_FILE="$TMP/Tenancy agreement.pdf"
  export PAI_SMOKE_KB_QUESTION="How much notice do I have to give to end the tenancy, and how much is the bond?"
  export PAI_SMOKE_FACTS='[["The user works as a junior developer at Xero since 2023.","work"],["The user knows TypeScript, React and Python.","skill"]]'
  export PAI_SMOKE_WRITE="Frontend developer role at Kiwi Software. They want React and TypeScript experience."
  # Tasks: chat offers a task with a Create button; the planner writes a week plan from the task list.
  export PAI_SMOKE_TASK_CHAT="Remind me tomorrow at 9 AM to call the bank about my card"
  export PAI_SMOKE_PLAN=1
  # Agent: a real task planned by the local model. It writes a file and is asked to move one to the
  # Trash, which must wait for approval; the smoke test denies it, so nothing leaves the temp folder.
  export PAI_SMOKE_AGENT="Write a file called shopping.md that lists milk, eggs and bread, then move notes.txt to the Trash."
  export PAI_SMOKE_DEV_ASK="What does calc.py do, and is there a bug in it?"
fi
# Agent Centre + Developer Centre run in a temporary workspace with a small demo project.
export PAI_WORKSPACE="$TMP/workspace"
mkdir -p "$PAI_WORKSPACE/demo-project"
echo "Remember to water the plants." > "$PAI_WORKSPACE/notes.txt"
printf 'def add(a, b):\n    return a + b\n\n\ndef divide(a, b):\n    return a / b\n' > "$PAI_WORKSPACE/demo-project/calc.py"
printf 'import calc\n\n\ndef test_add():\n    assert calc.add(2, 3) == 5\n' > "$PAI_WORKSPACE/demo-project/test_calc.py"
echo "# Demo project" > "$PAI_WORKSPACE/demo-project/README.md"
export PAI_SMOKE_AGENT_PAGES=1
export PAI_SMOKE_PICK="$TMP"   # outside the home folder: must be refused
# Tasks run with or without Ollama: typed quick add, a reminder 1 minute ahead that must arrive as a
# notification, a repeating task in a #project, the planner and the projects page.
export PAI_SMOKE_TASKS=1
(cd "$ROOT/desktop" && npm run --silent build >/dev/null && \
  PAI_DATA_DIR="$TMP/data" PAI_SMOKE_OUT="$TMP/screens" PAI_SMOKE_PAGES="dashboard,tasks,projects,memory,knowledge,documents,agents,developer,settings,settings/models" \
  PAI_SMOKE_CHAT="$CHAT" PAI_SMOKE_RECALL="$RECALL" PAI_SMOKE_TEST=1 npx electron .)
echo "Smoke screenshots: $TMP/screens"
echo "All checks passed."
