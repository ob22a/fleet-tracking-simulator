# User guide

Open the simulator (by default <http://127.0.0.1:8099>) and type your name in the **You** box in the
top bar. Every change you make is recorded under that name.

The top bar switches between **Curate network** and **Live debug** and shows whether the live
stream is connected, whether the simulation is running, and the state of the feed to Spring
(`ok`, `paused`, `retrying`, `rejected`, `disabled`). When someone else changes the network, a
yellow notice says who.

Basemap buttons in the top-right corner: **Light** (default), **Streets** and **OSM**.

## Curate network

### Routes

A route is one corridor drawn from its start terminus to its end terminus. Buses run it outbound,
reverse at the end, and run it back inbound. It is published to Spring as two records.

1. Press **+ Draw route**.
2. Click along the road on the map, from start to end. Drag a point to move it; right-click a point
   to remove it; **Undo** removes the last one.
3. Optionally fill the code (next free `R<n>` by default), name, terminus names and colour.
4. **Save route.** Terminus stops are created, or reused if a stop is already there (that is how
   several routes share Meskel Square), and nearby stops are attached.

If the path is almost the same as an existing route you get a warning, because someone may already
have added it. **Save anyway** keeps both.

Click a route in the list (or on the map) to see its stops in order, rename it, change its colour,
**Edit path** or **Delete** it (press twice to confirm).

### Stops

Press **+ Add stops**, click the map, type the name, **Save stop**. Stops within 40 m of a route are
attached to it at the right place. Drag a stop on the map to move it. **Edit** renames a stop or
marks it a terminus.

### Congestion

Pick a route and **Pick on map**, then click the start and the end of the slow stretch. Set the
likelihood (share of time it is congested, 0–1) and the speed factor while congested (0.4 = 40% of
normal speed). Leave the hold fields blank to use the defaults.

### Buses

Pick a route and how many buses; codes become `R1-01`, `R1-02`, ... (or your prefix). Optional
speed and breakdown rate override the defaults for those buses. New buses join the route's start
gate queue. In the fleet list, **on/off** takes a bus out of service and **×** deletes it.

### Network

- **Check** lists problems (errors block publishing; warnings don't).
- **Publish…** sends stops, routes and buses to Spring's network import.
- **Export network** downloads the network as JSON, including congestion segments, colours and bus
  knobs, so another simulator can load it. **Spring package only** downloads exactly what Spring receives.
- **Import network file…** checks a file first and shows what it holds. Choose **Merge** (add and update
  by code, keep the rest) or **Replace** (start over). A file with any problem is refused whole, with a
  list of the problems and where they are; nothing changes. The command-line equivalent is
  `velocity-sim import-network FILE` (see the README).

### History

Who contributed and what changed, newest first. Click a person to see only their changes.

## Live debug

### Controls

**Run/Pause**, **Step** (one tick while paused), speed **1× to 20×**, and **Reset** (all buses back to
the start queues, optionally with a new seed). Under the controls, the counts of buses per state.

### Map

| Colour | State |
|---|---|
| green | moving |
| orange | in congestion |
| amber | held behind the bus ahead |
| blue | dwelling at a stop |
| purple | waiting at the start gate (drawn in a line behind the terminus, one lane per route) |
| grey | layover at the terminus |

Congested road stretches turn red. Offline buses are not drawn. Click a bus to inspect it; with GPS
noise on, a dashed ring shows its true position.

### Tabs

- **Buses**: every bus on the road, with state, direction and progress. Click one to open the
  inspector: measure, distance, speed, occupancy, next stop, gate position and release time, and
  actions: **Force offline**, **Spike occupancy**, **Change route at terminus**.
- **Offline**: every offline bus with where it stopped and whether it will recover by itself.
  **Bring online** puts it at the back of its route's start queue, so it departs late.
- **Roads**: congestion segments, live; **Jam it** forces congestion, **Clear** ends it.
- **Events**: gate releases, reversals, breakdowns, congestion, crowding, route changes, publishes.
- **Config**: the most useful settings, editable live. Each shows where its value comes from
  (`default`, `file`, `profile`, `env`, `runtime`). **Save to file** writes them into the YAML,
  keeping its comments; **Discard** drops live changes; **Reload file** re-reads the YAML.
