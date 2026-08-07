# Codex Token Monitor

> Questo progetto è stato pensato con amore da [kappu72@gmail.com](mailto:kappu72@gmail.com) e realizzato da Codex.

Un archivio SQLite locale delle chat di Codex, Claude Code e Cursor con widget
macOS da barra menu. Il widget mostra le ultime cinque chat attive e il dettaglio
per prompt, distinguendo sempre il provider e la disponibilita della telemetria.
Quando i transcript espongono contatori affidabili mostra i token misurati;
quando non li espongono mostra `N/D`, senza inventare stime. Per Codex calcola
anche il costo API OpenAI verificabile per singola chiamata.

## Come funziona

- Legge Codex (`~/.codex/state_5.sqlite` e rollout JSONL) **in sola lettura** e
  conserva metadati, chat principali, subagent, eventi e checkpoint token.
- Legge Claude Code da `~/.claude/projects/*/*.jsonl` e dai transcript dei
  subagent. Deduplica le righe parziali per ID risposta, associa le chiamate al
  prompt tramite la gerarchia `uuid`/`parentUuid` e importa i contatori token
  esatti, incluse cache read/write e iterazioni di fallback.
- Legge Cursor da `~/.cursor/projects/*/agent-transcripts/*/*.jsonl` e archivia
  i messaggi `<user_query>`, risposte e tool. Il conteggio include anche prompt
  conservati nei rami storici del transcript, non soltanto il ramo attivo. I
  transcript correnti non espongono contatori token, modello o timestamp
  affidabili: il monitor mostra token e costo `N/D` invece di stimarli. Il
  dettaglio di fatturazione resta disponibile nel
  [dashboard Cursor](https://docs.cursor.com/account/pricing).
- Archivia ogni record originale importato in `rollout_events.raw_json` e crea
  proiezioni normalizzate per messaggi, tool, prompt e checkpoint.
- Normalizza messaggi, tool, checkpoint token, prompt completi, tool dinamici e
  relazioni parent/child in tabelle indicizzate.
- Calcola il consumo di un prompt come differenza tra due checkpoint cumulativi.
- Per Codex riconcilia ogni chiamata modello con `last_token_usage` e calcola il
  costo in USD usando il listino OpenAI versionato. Input non in cache, cache
  read, cache write e output restano voci separate; i token di reasoning, gia
  compresi nell'output, non vengono addebitati due volte.
- Applica la maggiorazione long-context per singola chiamata sopra 272.000 token
  di input e conserva ogni riga di calcolo con tariffa e classe di contesto.
- Usa aritmetica intera in pico-dollari (`1 USD = 10^12 pico-USD`): nessun
  arrotondamento interviene nel calcolo o nella somma. La UI conserva fino a
  dodici decimali, la stessa precisione pico-USD del database.
- Se modello, velocita o telemetria non sono riconciliabili, registra `N/D` e
  non presume alcuna tariffa. Il totale chat viene marcato `Parziale` finche
  almeno un prompt non ha un costo esatto.
- Scrive esclusivamente nel proprio database locale, senza modificare i tre
  provider:
  `~/Library/Application Support/Codex Token Monitor/usage.sqlite3`.
- Mantiene anche lo storico delle diverse versioni dei metadati di un thread.
- Protegge la directory con permessi `0700` e database/WAL con `0600`.

I formati locali dei transcript non sono API pubbliche stabili. Per questo il
collector isola la compatibilita in un solo file, applica guardie di schema e il
widget usa esclusivamente il nostro schema SQLite stabile. La versione corrente
dello schema e `5`.

## Dati archiviati

- `chats`: indice compatto usato dal widget, con provider e disponibilita dei
  contatori token.
- `prompts`: prompt completo, contesto del turno, modello, reasoning effort,
  service tier, origine del timestamp e consumo derivato quando disponibile.
- `rollout_events`: copia integrale di ogni record JSONL, con indici comuni.
- `message_events`, `tool_events`, `token_checkpoints`: proiezioni normalizzate
  che puntano al record integrale.
- `thread_snapshots`, `thread_state_history`: metadati completi presenti nel DB
  Codex, correnti e storici.
- `spawn_edges`, `dynamic_tools`: gerarchia agenti e strumenti dinamici.
- `pricing_rates`: snapshot versionato del listino ufficiale in USD per milione
  di token, con URL sorgente e data di acquisizione.
- `prompt_costs`: esito rigoroso del calcolo per prompt e costi interi in
  pico-dollari; conserva anche il motivo quando il costo e `N/D`.
- `cost_line_items`: una riga verificabile per ogni chiamata modello, con token,
  classe short/long, tariffe applicate e costi per componente.
- `rollout_imports`, `source_state`: audit e stato dell'import incrementale.

Il database contiene quindi anche prompt completi, risposte, output dei tool e
percorsi locali. Può includere dati riservati o segreti comparsi nelle chat: non
va sincronizzato su cloud, allegato a ticket o incluso in backup non cifrati.

## Prerequisiti

Codex Token Monitor si compila e funziona interamente in locale. Prima di
installarlo servono:

- **macOS 14 Sonoma o successivo**. L'app non supporta Windows o Linux.
- **Almeno un provider gia utilizzato in locale** tra:
  - Codex, con `~/.codex/state_5.sqlite` oppure
    `~/.codex/sqlite/state_5.sqlite`;
  - Claude Code, con transcript sotto `~/.claude/projects/`;
  - Cursor, con transcript sotto `~/.cursor/projects/`.
- **Xcode Command Line Tools**, che forniscono il compilatore Swift, gli SDK di
  macOS e Python 3 usato dal collector. Per installarli:

  ```bash
  xcode-select --install
  ```

  Se macOS risponde che sono già installati, non occorre fare altro. Puoi
  controllare l'ambiente con:

  ```bash
  xcode-select -p
  swift --version
  /usr/bin/python3 --version
  ```

Non servono chiavi API, Homebrew, un server SQL o dipendenze da scaricare
separatamente. Il collector eseguito manualmente rispetta `CODEX_HOME`,
`CLAUDE_CONFIG_DIR` e `CURSOR_HOME`; il LaunchAgent installato usa i percorsi
standard dell'account macOS.

> **Privacy:** il database locale archivia anche prompt completi, risposte e
> output dei tool. Installalo soltanto su un Mac e un account utente di cui ti
> fidi e non sincronizzare il database su servizi cloud non cifrati.

## Installazione rapida

Apri Terminale e clona il repository:

```bash
git clone https://github.com/mea-world/codex-token-monitor.git
cd codex-token-monitor
```

Avvia quindi l'installer:

```bash
./install-local.sh
```

Non è necessario eseguire lo script con `sudo`. L'installer compila e firma
l'app direttamente sul Mac, quindi:

1. installa il widget in `~/Applications/Codex Token Monitor.app`;
2. installa il collector in
   `~/Library/Application Support/Codex Token Monitor/collector.py`;
3. crea un LaunchAgent che aggiorna i dati ogni 30 secondi;
4. se rileva Codex, aggiunge gli hook globali `UserPromptSubmit`, `Stop` e
   `SessionEnd` a `~/.codex/hooks.json`, senza eliminare quelli esistenti;
5. se necessario crea una copia `hooks.json.backup-<data>` del file Codex;
6. apre automaticamente l'app, visibile come misuratore nella barra menu.

Il database viene creato al primo aggiornamento in:

```text
~/Library/Application Support/Codex Token Monitor/usage.sqlite3
```

La prima indicizzazione puo richiedere piu tempo delle successive se esistono
gia molte task locali. Claude Code e Cursor vengono aggiornati dalla scansione
periodica e non richiedono hook o modifiche alla loro configurazione. Il
database cresce con il numero e la dimensione dei transcript conservati.

### Autorizzare gli hook in Codex (solo se installato)

Gli hook aggiunti dall'installer non vengono eseguiti finché non sono stati
esaminati e autorizzati. Dopo l'installazione:

1. apri Codex;
2. segui l'avviso di revisione degli hook oppure, nella Codex CLI, esegui
   `/hooks`;
3. controlla che i tre hook eseguano il collector installato in
   `~/Library/Application Support/Codex Token Monitor/collector.py`;
4. autorizza gli hook se la definizione corrisponde.

Codex lega l'autorizzazione alla definizione esatta dell'hook: dopo un
aggiornamento potrebbe chiedere una nuova revisione. Se non autorizzi gli hook,
il monitor continua comunque a funzionare tramite la scansione periodica, ma
gli aggiornamenti possono essere meno immediati.

Per maggiori dettagli sul controllo e sulla fiducia degli hook consulta la
[documentazione ufficiale Codex](https://learn.chatgpt.com/docs/hooks.md).

### Controllare che l'installazione sia riuscita

Il widget deve comparire nella barra menu. Dal Terminale puoi inoltre verificare
app, LaunchAgent e database con:

```bash
test -d "$HOME/Applications/Codex Token Monitor.app" && echo "App installata"
launchctl print "gui/$(id -u)/com.kappu.codex-token-monitor.collector"
ls -lh "$HOME/Library/Application Support/Codex Token Monitor/usage.sqlite3"
```

Aprendo il widget vedrai le ultime cinque task locali dei provider supportati,
ognuna con il proprio badge. `N/D` indica che il transcript non contiene una
misura rigorosa; `Parziale` indica che soltanto una parte del totale e
misurabile o prezzabile. Per Cursor anche l'orario per messaggio e `N/D`, perche
il JSONL conserva l'ordine ma non un timestamp affidabile.

## Compilazione e test senza installazione

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s Tests -v
./build-app.sh
```

L'app costruita si trova in `dist/Codex Token Monitor.app`. Avviandola, il
collector incorporato indicizza automaticamente le chat locali ogni 12 secondi.

## Query utili

Ultime cinque chat:

```sql
SELECT provider, title, updated_at_ms, model, tokens_used, usage_available
FROM chats
WHERE archived = 0 AND source_kind = 'user'
ORDER BY updated_at_ms DESC
LIMIT 5;
```

Prompt di una chat:

```sql
SELECT prompt_preview, model, reasoning_effort, service_tier,
       usage_available, timestamp_source,
       input_tokens, cached_input_tokens,
       output_tokens, reasoning_output_tokens, total_tokens
FROM prompts
WHERE thread_id = ?
ORDER BY submitted_at_ms DESC;
```

Costo token API per prompt:

```sql
SELECT p.prompt_preview, pc.model, pc.service_tier, pc.status,
       pc.status_detail, pc.request_count,
       pc.total_cost_picusd,
       printf('$%.12f', pc.total_cost_picusd / 1000000000000.0) AS costo_usd
FROM prompts p
JOIN prompt_costs pc ON pc.turn_id = p.turn_id
WHERE p.thread_id = ?
  AND pc.pricing_version = (
      SELECT value FROM metadata WHERE key = 'pricing_version'
  )
ORDER BY p.submitted_at_ms DESC;
```

Eventi originali di un turno:

```sql
SELECT timestamp_ms, record_type, event_type, role, tool_name, raw_json
FROM rollout_events
WHERE thread_id = ? AND turn_id = ?
ORDER BY timestamp_ms, source_line;
```

## Perimetro del costo

- Per Codex il valore mostrato e il costo esatto dei token secondo il listino
  API OpenAI registrato, non una stima. Non equivale pero al consumo dei crediti
  ChatGPT o Codex del workspace: questi non sono esposti nei transcript locali.
- Per Claude Code i contatori token sono importati dal transcript, ma il costo
  resta `N/D`: il calcolo rigoroso richiede tariffa del modello/iterazione,
  durata della cache e altre dimensioni che il monitor non deve presumere. Il
  breakdown dei token di ragionamento resta anch'esso `N/D` quando Claude non
  lo espone separatamente dall'output.
- Per Cursor transcript locali correnti non contengono contatori fatturabili:
  token e costo restano `N/D`. Il monitor non usa l'occupazione della context
  window come sostituto del consumo cumulativo.
- Costi a chiamata di tool come web search, container o storage non sono inclusi,
  perche il transcript non offre una corrispondenza fatturabile completa. Non
  vengono stimati.
- Le tariffe sono quelle della versione indicata in `metadata.pricing_version`;
  aggiornare il listino crea una nuova versione e permette di ricalcolare senza
  perdere l'audit precedente.
- I token di input includono il contesto reinviato a ogni chiamata del modello;
  un singolo prompt che usa molti tool può quindi consumare molto più della sua
  sola lunghezza testuale.
- Una futura versione di Codex, Claude Code o Cursor potrebbe cambiare schema o
  formato JSONL; il collector segnala l'errore senza modificare i file sorgente.

## Crediti

Questo progetto è stato pensato con amore da
[kappu72@gmail.com](mailto:kappu72@gmail.com) e realizzato da Codex.

## Licenza

Codex Token Monitor è distribuito con licenza [MIT](LICENSE).
