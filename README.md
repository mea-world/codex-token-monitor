# Codex Token Monitor

> Questo progetto è stato pensato con amore da [kappu72@gmail.com](mailto:kappu72@gmail.com) e realizzato da Codex.

Un archivio SQLite completo delle chat Codex locali con widget macOS da barra
menu. Il widget mostra il consumo e il costo token API delle ultime cinque chat
attive e il dettaglio per prompt, inclusi modello, reasoning effort e velocita
usati per ogni domanda; il database conserva
anche i dati necessari per viste future. L'interfaccia usa una finestra ampia,
caratteri grandi, contrasto elevato e numeri completi con separatori delle
migliaia per facilitare la lettura.

## Come funziona

- Legge `~/.codex/state_5.sqlite` **in sola lettura** e conserva l'intera riga
  di metadati di ogni thread, incluse chat principali e subagent.
- Archivia ogni record originale dei rollout JSONL in `rollout_events.raw_json`:
  messaggi, contesti, tool call/output, reasoning cifrato, allegati, compaction,
  eventi applicativi e checkpoint token.
- Normalizza messaggi, tool, checkpoint token, prompt completi, tool dinamici e
  relazioni parent/child in tabelle indicizzate.
- Calcola il consumo di un prompt come differenza tra due checkpoint cumulativi.
- Riconcilia ogni chiamata modello con `last_token_usage` e calcola il costo in
  USD usando il listino OpenAI versionato. Input non in cache, cache read, cache
  write e output restano voci separate; i token di reasoning, gia compresi
  nell'output, non vengono addebitati due volte.
- Applica la maggiorazione long-context per singola chiamata sopra 272.000 token
  di input e conserva ogni riga di calcolo con tariffa e classe di contesto.
- Usa aritmetica intera in pico-dollari (`1 USD = 10^12 pico-USD`): nessun
  arrotondamento interviene nel calcolo o nella somma. La UI conserva fino a
  dodici decimali, la stessa precisione pico-USD del database.
- Se modello, velocita o telemetria non sono riconciliabili, registra `N/D` e
  non presume alcuna tariffa. Il totale chat viene marcato `Parziale` finche
  almeno una domanda non ha un costo esatto.
- Scrive esclusivamente nel proprio database locale, senza modificare Codex:
  `~/Library/Application Support/Codex Token Monitor/usage.sqlite3`.
- Mantiene anche lo storico delle diverse versioni dei metadati di un thread.
- Protegge la directory con permessi `0700` e database/WAL con `0600`.

Il formato dei transcript è dichiarato da OpenAI come non stabile. Per questo
il collector isola la compatibilità in un solo file e il widget usa esclusivamente
il nostro schema SQLite stabile. La versione corrente dello schema è `4`.

## Dati archiviati

- `chats`: indice compatto usato dal widget.
- `prompts`: prompt completo, contesto del turno, modello, reasoning effort,
  service tier e consumo derivato.
- `rollout_events`: copia integrale di ogni record JSONL, con indici comuni.
- `message_events`, `tool_events`, `token_checkpoints`: proiezioni normalizzate
  che puntano al record integrale.
- `thread_snapshots`, `thread_state_history`: metadati completi presenti nel DB
  Codex, correnti e storici.
- `spawn_edges`, `dynamic_tools`: gerarchia agenti e strumenti dinamici.
- `pricing_rates`: snapshot versionato del listino ufficiale in USD per milione
  di token, con URL sorgente e data di acquisizione.
- `prompt_costs`: esito rigoroso del calcolo per domanda e costi interi in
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
- **Codex installato e già utilizzato almeno una volta in locale**. Prima
  dell'installazione apri Codex e completa almeno una task: il monitor deve
  trovare `~/.codex/state_5.sqlite` oppure
  `~/.codex/sqlite/state_5.sqlite`.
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

Non servono una chiave API OpenAI, Homebrew, un server SQL o dipendenze da
scaricare separatamente. La configurazione standard usa la directory Codex
`~/.codex`; un `CODEX_HOME` personalizzato non è ancora supportato dall'intero
ciclo app/LaunchAgent.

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
4. aggiunge gli hook globali `UserPromptSubmit`, `Stop` e `SessionEnd` a
   `~/.codex/hooks.json`, senza eliminare quelli esistenti;
5. crea una copia `hooks.json.backup-<data>` se il file degli hook esiste già;
6. apre automaticamente l'app, visibile come misuratore nella barra menu.

Il database viene creato al primo aggiornamento in:

```text
~/Library/Application Support/Codex Token Monitor/usage.sqlite3
```

La prima indicizzazione può richiedere più tempo delle successive se Codex ha
già molte task locali. Il database cresce con il numero e la dimensione dei
transcript conservati.

### Autorizzare gli hook in Codex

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

Aprendo il widget vedrai le ultime cinque task locali. `N/D` indica che il
transcript non contiene abbastanza dati per assegnare un costo rigoroso;
`Parziale` indica che soltanto alcune domande della task sono prezzabili.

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
SELECT title, updated_at_ms, model, tokens_used
FROM chats
WHERE archived = 0 AND source_kind = 'user'
ORDER BY updated_at_ms DESC
LIMIT 5;
```

Prompt di una chat:

```sql
SELECT prompt_preview, model, reasoning_effort, service_tier,
       input_tokens, cached_input_tokens,
       output_tokens, reasoning_output_tokens, total_tokens
FROM prompts
WHERE thread_id = ?
ORDER BY submitted_at_ms DESC;
```

Costo token API per domanda:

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

- Il valore mostrato e il costo esatto dei token secondo il listino API OpenAI
  registrato, non una stima. Non equivale pero al consumo dei crediti ChatGPT o
  Codex del workspace: questi non sono esposti nei transcript locali.
- Costi a chiamata di tool come web search, container o storage non sono inclusi,
  perche il transcript non offre una corrispondenza fatturabile completa. Non
  vengono stimati.
- Le tariffe sono quelle della versione indicata in `metadata.pricing_version`;
  aggiornare il listino crea una nuova versione e permette di ricalcolare senza
  perdere l'audit precedente.
- I token di input includono il contesto reinviato a ogni chiamata del modello;
  un singolo prompt che usa molti tool può quindi consumare molto più della sua
  sola lunghezza testuale.
- Una futura versione di Codex potrebbe cambiare schema o formato JSONL; il
  collector segnala l'errore senza modificare i file Codex.

## Crediti

Questo progetto è stato pensato con amore da
[kappu72@gmail.com](mailto:kappu72@gmail.com) e realizzato da Codex.

## Licenza

Codex Token Monitor è distribuito con licenza [MIT](LICENSE).
