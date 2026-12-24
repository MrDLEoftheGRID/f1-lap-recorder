# F1 Lap Recorder

Saves every lap you drive in the F1 game to a file on your own computer: lap and sector times, and a trace of the whole lap (speed, throttle, brake, steering, gear, tire temperatures, position on the track and about 70 more values, 10 times a second).

- Plain Python. No other packages, no account, no server. Nothing leaves your computer.
- The laps go into one SQLite file, `laps.db`, that many programs can open. Laps and traces also export to CSV for a spreadsheet.
- Reads all 17 packet types of the game's **UDP format 2026**.

Made by **Mr. DLE** of [idriveaminivan.com](https://idriveaminivan.com).

## What you need

- **F1 25 with the 2026 Season Pack.** Older formats are not read.
- Python 3.8 or newer ([python.org](https://www.python.org/downloads/); on Windows tick "Add python.exe to PATH").
- In the game: **Settings > Telemetry Settings**: UDP Telemetry **On**, UDP Port **20777**, UDP Format **2026**. On a console also set **UDP Broadcast Mode On**, or put this computer's address in **UDP IP Address**.

## Record

1. Download this repository (Code > Download ZIP), unpack it and open a terminal in the folder.
2. Run `python lap_recorder.py` (on a Mac or Linux: `python3 lap_recorder.py`).
3. Drive. Every finished lap shows up in the window. Stop with Ctrl+C.

A lap is saved when you cross the line, so start the recorder before the lap you want.

## Look at your laps

| Command | What you get |
|---|---|
| `python lap_recorder.py laps` | The list of recorded laps, each with a number |
| `python lap_recorder.py export-laps laps.csv` | All laps as a spreadsheet |
| `python lap_recorder.py export-trace 12 lap12.csv` | Lap number 12 of the list, 10 rows a second |

## Settings

The first run makes `recorder.cfg`:

| Setting | Choices |
|---|---|
| `level` | `A` lap and sector times only. `B` (standard) adds the trace. `C` adds every packet at full rate, a few MB a lap |
| `cars` | `me` (standard) or `all`: every car on the grid, 22 times the data |
| `host` | `0.0.0.0` (standard) takes telemetry from any device on your network. `127.0.0.1` only from this computer |
| `port` | `20777`, the game's standard port |
| `database` | The file for the laps, `laps.db` |

**Another telemetry program already uses port 20777?** Only one can hold it. Use the [F1 Telemetry Forwarder](https://github.com/MrDLEoftheGRID/f1-telemetry-forwarder), which sends each program its own copy, and set `port` here to the port it sends to.

**Other people's names:** in online races the game can send the names of other drivers, and they are stored in `laps.db`. Think of that before you share the file.

## Inside `laps.db`

| Table | One row per |
|---|---|
| `laps` | lap: circuit, session, lap time, sectors, valid, pit lap |
| `lap_trace` | lap: `data` is zlib-compressed JSON with `fields` and `rows` |
| `lap_raw` | lap, level C only: the packets, zlib-compressed. Each is packet id (uint8), session time (float32), length (uint16), bytes |
| `sessions` | session: circuit, type, weather, track length |
| `session_data` | session and kind, zlib-compressed JSON: weather forecast, setups, participants, lap history, tire sets, final classification |
| `events` | game event: fastest lap, penalty, collision, overtake, safety car and so on |

Reading a trace in Python:

```python
from lap_recorder import Store
trace = Store("laps.db").trace(12)
speed = trace["fields"].index("speed_kph")
print(max(row[speed] for row in trace["rows"]))
```

`f1_2026.py` holds the packet decoders and can be used by itself. Wheels are always in the order rear left, rear right, front left, front right.

## Tests

`python test_recorder.py` (made-up packets, no game needed).

## License

MIT, see [LICENSE](LICENSE). Packet layouts are from EA's published telemetry document. Not connected with, or approved by, Electronic Arts, Codemasters or Formula 1.
