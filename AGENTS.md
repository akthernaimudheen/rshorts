# PromptToShort Engineering Instructions

## Core rule

Do not modify code blindly.

Before changing anything:
1. Inspect the repository structure.
2. Identify the existing implementation.
3. Identify dependencies and existing patterns.
4. Identify what is already working.
5. Create a short implementation plan.
6. Make changes incrementally.
7. Run relevant tests after each logical stage.
8. Run the production frontend build.
9. Visually inspect the resulting UI.
10. Fix regressions before declaring completion.

## Protect existing functionality

The existing PromptToShort cloud migration is already implemented and verified.

Do NOT unnecessarily rewrite or replace:
- storage.py
- worker.py
- app.py
- beta_gate.py
- api_security.py
- Dockerfile
- docker-compose.yml
- production storage abstraction
- Supabase job queue
- R2 integration
- API routing
- authentication
- existing backend APIs

Only modify backend code if the frontend changes genuinely require it.

## Frontend principles

The frontend must:
- remain compatible with the existing API
- respect VITE_API_URL
- work on Cloudflare Pages
- preserve SPA routing
- remain responsive
- work on desktop and mobile
- preserve existing authentication
- preserve existing video generation functionality

Do not replace working functionality with mock functionality.

Do not hardcode API URLs.

Do not introduce fake data into production UI.

## Design principles

PromptToShort should look like a premium AI SaaS product.

Avoid:
- generic AI gradients
- excessive glassmorphism
- AI robot imagery
- excessive rounded cards
- visual clutter
- unnecessary animations
- template-like dashboard design
- fake statistics
- fake testimonials
- fake customer logos

Prioritize:
- typography
- hierarchy
- whitespace
- real product screenshots/video
- clear CTAs
- strong product demonstration
- restrained animation
- accessibility
- performance

## Quality gate

A task is NOT complete merely because:
- code compiles
- tests pass
- the page renders

The agent must also verify:
- visual hierarchy
- responsive behavior
- navigation
- CTA behavior
- authentication
- API calls
- video generation flow
- error states
- loading states
- empty states
- accessibility
- production build

## Safety

Never expose:
- API keys
- OAuth secrets
- database credentials
- Cloudflare credentials
- R2 credentials
- private tokens
- .env contents

Never commit secrets.

## Git discipline

Before large changes:
- inspect git status
- inspect recent commits
- do not discard existing user work
- do not reset/revert unrelated changes

Keep changes logically separated.

## Reporting

At the end report:

1. What was inspected
2. What was changed
3. Files changed
4. Tests run
5. Build result
6. Visual verification result
7. Remaining issues
8. Recommended next step


## Agent operating protocol

For any task larger than a small isolated edit:

1. Inspect first.
2. Produce a plan.
3. Identify files that will change.
4. Identify files that must remain untouched.
5. Check git status.
6. Implement one logical phase.
7. Run relevant tests.
8. Run the production build.
9. Visually inspect the result when UI work is involved.
10. Review the git diff.
11. Report failures honestly.
12. Stop if an unrelated or unexpected error appears.

Never:
- hide errors
- suppress failing tests
- delete tests to make a build pass
- replace real functionality with mocks
- rewrite working architecture unnecessarily
- install dependencies without explaining why
- modify backend infrastructure for a frontend-only task
- declare completion when verification has not been performed