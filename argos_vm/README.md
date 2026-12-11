# Argos on Grok Bot's VM → Office App (read only)

`argos_snapshots.py` runs on Grok Bot's VM. It reads every Argos station's live values and active alarms and posts them to the Office App (`POST /pumps/api/agent/scada/snapshots`). The Pump Assistant then answers "what's Hodges reading?" with the number and how old it is. A reading older than `SCADA_SNAPSHOT_STALE_MINUTES` (default 30) is called stale.

**Read only.** Argos is only ever sent a GET to `/system`, `/system/{id}/live` or `/system/{id}/alarm`. The script refuses anything else before sending it. The Office App also refuses any snapshot that carries a command (start, stop, reset, ack, setpoint…). Give the script an Argos access key with **Read data** only: Write data, Remote access and Ack alarms all off.

## Setup

1. On Railway, set `SCADA_SNAPSHOT_KEY` on the **Office App** to a new random value. This key opens only the snapshot route. It can't read jobs, photos or threads.
2. On the VM (Python 3.9+, no packages needed), set:

   | Variable | Value |
   |---|---|
   | `NETBITER_ACCESS_KEY` | Argos API access key (read only) |
   | `OFFICE_APP_URL` | `https://web-production-01609.up.railway.app` |
   | `SCADA_SNAPSHOT_KEY` | the same value as on Railway |
   | `ARGOS_STATION_NAMES` | optional: `Argos name=Office name;…` when the names differ |

3. Check: `python3 argos_snapshots.py --dry-run` prints what would be sent and posts nothing.
4. Run it every 10 minutes from cron:

   ```
   */10 * * * * cd /path/to/argos_vm && python3 argos_snapshots.py >> argos.log 2>&1
   ```

   Or keep it running with `python3 argos_snapshots.py --every 10`.

## Without an Argos API key

If Grok Bot reads Argos some other way (for example the logged-in Argos dashboard), it can post what it read itself:

```
echo '{"snapshots":[{"station":"Hodges Funeral Home","captured_at":"2026-12-11T15:00:00Z","source":"argos-vm",
  "live":{"online":true,"running":true,"pressure_psi":62,"flow_gpm":118,"amps":31,"hz":54,"setpoint_psi":65,
          "alarms":[],"faults":[],"notes":"read from the Argos dashboard"}}]}' | python3 argos_snapshots.py --stdin
```

`captured_at` must be the time Argos showed the reading, not the time it was posted.
