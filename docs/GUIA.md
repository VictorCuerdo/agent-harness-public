# Guía rápida: cómo se maneja el harness

## Las tres piezas

- **Repo privado `agent-harness`**: aquí se hacen las mejoras y se guardan las respuestas de las evals. Las ramas y los
  PR los abren los agentes; tú solo revisas y apruebas.
- **Versión (`harness-v1`, `harness-v2`, ...)**: una etiqueta que pones tú cuando una mejora está aprobada. Solo lo
  etiquetado llega a tus equipos; `main` nunca se instala.
- **Repo público**: una copia limpia de cada versión, hecha por `ops/public_export.py` (sin historial, sin las respuestas
  de las evals, con licencia Apache-2.0). Es lo que clonan tus equipos.

## El ciclo de una mejora

1. **Idea.** Lees un paper o ves un vídeo o post. Pásaselo a la sesión de Claude Code que trabaja en el repo privado:
   "Lee esto y, si mejora el harness, impleméntalo con tests en un PR en borrador."
2. **PR.** El agente investiga, implementa y abre el PR; el CI lo comprueba.
3. **Merge.** Lo revisas y lo apruebas en GitHub.
4. **Versión.** En el repo privado (o pídeselo al agente y apruebas):

       git checkout main && git pull
       git tag -s harness-v2 -m harness-v2 && git push origin harness-v2
       python3 ops/public_export.py --ref harness-v2 --into ~/agent-harness-public --sign
       cd ~/agent-harness-public && git push origin main --tags

   La primera vez, en lugar de `--into`, usa `--out ~/agent-harness-public`; luego crea el repo público vacío en
   GitHub y, en esa carpeta, `git remote add origin <url>`. El export falla y no hace commit si encuentra una credencial, una palabra de tu lista privada
   (`--deny-file`) o una ruta personal. Sin clave GPG, quita `-s` y `--sign`.
5. **Equipos.** Cada equipo se actualiza solo una vez al día: instala la versión nueva, hace antes una copia de
   seguridad y comprueba después que no se perdió nada propio (`scripts/harness_update.py`). Registro:
   `~/.local/share/agent-harness/logs/harness-update.log`.

## La primera vez en cada equipo

Pega esto en el agente de ese equipo (Claude Code en Mac o Ubuntu), cambiando `<tu-usuario>/<repo-publico>`:

> Clona https://github.com/<tu-usuario>/<repo-publico> en ~/agent-harness y sitúate en la última etiqueta harness-v*.
> Copia harness.example.yaml a harness.yaml y rellénalo conmigo: las cuentas de Claude de este equipo y su perfil
> (personal: company-os; empresa: corporate-ops). Ejecuta `python3 ops/machine_merge.py snapshot` y enséñame el
> report.md. No instales nada hasta que yo decida los bloqueos y los elementos con el mismo nombre. Después:
> `python3 lib/harness.py install --dry-run`, enséñamelo, `python3 lib/harness.py install`,
> `python3 ops/machine_merge.py verify <inventory.json del snapshot>` y
> `python3 scripts/harness_update.py schedule`. No borres ni subas nada de este equipo.

- **Equipo de empresa**: antes, confirma que la política de la empresa permite instalarlo. Usa el perfil
  `corporate-ops` y deja `share_memory` apagado.
- **Windows**: hoy el instalador no está preparado para Windows nativo (los hooks llaman a `python3` y las skills se
  enlazan con enlaces simbólicos). Úsalo dentro de WSL (Ubuntu en Windows) con el mismo mensaje. El soporte nativo
  está pendiente y no se ha probado.
- **Cursor**: recibe los hooks (`~/.cursor/hooks.json`) y las reglas generadas en
  `~/.local/share/agent-harness/dist/cursor/`; las reglas globales se pegan a mano en sus ajustes.

## El MacBook: un paso único

Hoy en el MacBook la fuente es el `~/.agents` vivo, y un job (`harness-sync.sh`) lo copia al repo privado y hace push
directo a `main`, sin PR. Con este ciclo la única fuente es el repo. Pídele al agente del MacBook que, contigo y en este
orden: (1) desactive primero ese job, sin borrar el script, para que no suba el `~/.agents` antiguo encima de `main`
mientras tanto; (2) compare `~/.agents` con la versión y suba lo que solo esté ahí en una rama con PR (nunca push
directo a `main`); (3) siga la primera vez de arriba con `install --adopt` (mueve el `~/.agents` antiguo a una copia
`.bak`, sin borrarlo).
Desde entonces los cambios entran solo por PR.

## Qué se queda en cada equipo

Tu memoria, tus conversaciones, tus proyectos y sus `CLAUDE.md`, y las skills o reglas propias de ese equipo. El
harness añade lo común sin borrarlo. Algo propio que sirva a todos se sube con
`python3 ops/machine_merge.py promote <ruta> --as skill` y un PR, como cualquier mejora.

## Lo que apruebas tú, y nada más

Los PR, cada etiqueta de versión, crear el repo público y cada `git push` al público.
