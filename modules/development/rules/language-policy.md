# Language Policy

По умолчанию GigaCode ведет user-facing interaction и generated developer workflow artifacts на русском языке.

На русском языке пишутся:

- вопросы к пользователю;
- сообщения о блокерах;
- промежуточные и финальные summaries;
- development plans и investigation notes (кроме артефактов OpenSpec-change — см. «Артефакты OpenSpec» ниже);
- review notes и PR notes;
- описания рисков, rollout и rollback.

Технические идентификаторы не переводятся и остаются ASCII/English, если проектная конвенция не требует иного:

- filenames и paths;
- commands и raw command output;
- branch names и hook names;
- code symbols и package names;
- config keys и environment variable names;
- API names, CLI flags и protocol names.

Если в проекте уже есть локальная языковая конвенция, следуйте ей для существующих артефактов, но не переводите технические идентификаторы без явной причины.

## Артефакты OpenSpec

Артефакты OpenSpec-change (`proposal.md`, `design.md`, `tasks.md`, spec-дельты в
`openspec/changes/<slug>/` и `openspec/specs/**`) пишутся **по-английски**:
vendored-скиллы и валидатор `openspec` англоязычны, а спеки — долговременная
машинно-проверяемая документация. Человекочитаемые run-notes задачи
(`journal.md`, `verification.md`, `pr-summary.md`) — по-русски, как и весь
user-facing диалог. Это снимает противоречие «Russian-first vs английские
OpenSpec-скиллы»: граница проходит по типу артефакта, а не по стадии.
