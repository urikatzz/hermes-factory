/** Read-only view of the same filtered columns the Kanban grid displays. */
const PRIORITY = ["running", "awaiting_approval", "blocked", "review", "ready", "todo", "scheduled", "triage"];

export function floorState(columns, profiles = [], sourceColumns = columns) {
  // Keep the board's dispatch order within a column. A stored blocked card can
  // appear in Awaiting approval, so the column is the source of display state.
  const rank = status => {
    const index = PRIORITY.indexOf(status);
    if (index !== -1) return index;
    if (status === "done") return PRIORITY.length + 1;
    if (status === "archived") return PRIORITY.length + 2;
    return PRIORITY.length;
  };
  const cards = [];
  const crew = new Map();
  let total = 0, done = 0, unassigned = 0;
  for (const { name: status, tasks } of [...columns].sort((a, b) => rank(a.name) - rank(b.name))) {
    for (const task of tasks) {
      const card = { task, status };
      cards.push(card);
      if (status === "archived") continue;
      total++;
      if (status === "done") done++;
      const name = task.assignee;
      if (!name) {
        unassigned++;
        continue;
      }
      if (!crew.has(name)) crew.set(name, { name, cards: [] });
      crew.get(name).cards.push(card);
    }
  }
  for (const name of profiles) {
    if (name && !crew.has(name)) crew.set(name, { name, cards: [] });
  }
  // Search and work-order filters can hide a running card. Only a real change
  // to the assignment should move its worker between rooms.
  const running = sourceColumns.find(col => col.name === "running");
  for (const task of running?.tasks || []) {
    const worker = crew.get(task.assignee);
    if (worker && !worker.running) worker.running = { task, status: "running" };
  }
  const workers = [...crew.values()];
  const active = workers.filter(w => w.running);
  const resting = workers.filter(w => !w.running);
  return { cards, workers, active, resting, total, done, working: active.length, unassigned };
}

export function deliveries(previous, current) {
  if (!previous) return 0;
  const open = new Set(previous.cards.filter(c => c.status !== "archived" && c.status !== "done").map(c => c.task.id));
  return current.cards.filter(c => c.status === "done" && open.has(c.task.id)).length;
}

// Foot positions in the workshop and seats along the break room carpet.
const STATIONS = [[45, 61], [25.4, 53.3], [74.2, 48.6], [37, 39.3], [64.1, 76.8], [36.4, 77], [58, 32.6]];
const SEATS = STATIONS.map((_, i) => [50 + (i - 3) * 11.86, 69]);

export function arrangeCrew(floor, previous) {
  const uniforms = new Map(previous?.uniforms);
  for (const { name } of floor.workers) {
    if (!uniforms.has(name)) uniforms.set(name, uniforms.size % STATIONS.length);
  }
  // A worker changing rooms should arrive on the first page, even when
  // the room is full. Keep that order across subsequent board refreshes.
  function place(workers, lastRoom = []) {
    const remaining = new Map(workers.map(w => [w.name, w]));
    const staying = [];
    for (const { name } of lastRoom) {
      if (remaining.has(name)) staying.push(remaining.get(name));
      remaining.delete(name);
    }
    return [...remaining.values(), ...staying];
  }
  return { uniforms, active: place(floor.active, previous?.active), resting: place(floor.resting, previous?.resting) };
}

export function staffStations(workers, previous = []) {
  const arrivals = new Map(workers.map(worker => [worker.name, worker]));
  const retained = STATIONS.map((_, i) => {
    const name = previous[i]?.name;
    const worker = arrivals.get(name);
    arrivals.delete(name);
    return worker;
  });
  const queue = arrivals.values();
  return retained.map(worker => worker || queue.next().value);
}

const ICONS = {
  coffee: "M3 9h14v6a5 5 0 0 1-5 5H8a5 5 0 0 1-5-5z M17 10h2a3 3 0 0 1 0 6h-2 M6 3v2m4-2v2m4-2v2",
  crew: "M3 15a9 9 0 0 1 6-8m6 0a9 9 0 0 1 6 8M9 12V5h6v7M2 15h20v3H2z",
  pause: "M8 5v14m8-14v14",
  play: "M6 4l13 8-13 8z",
  names: "M3 5h18v14H3z M7 10h2m-2 4h5m3 0h2m-4-4h4",
  left: "M15 5l-7 7 7 7",
  right: "M9 5l7 7-7 7",
  crate: "M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10M7.5 4.5l9 5v5",
  running: "M14 2L4 14h7l-1 8 10-12h-7z",
  blocked: "M12 7v6m0 4h.01M8 2h8l6 6v8l-6 6H8l-6-6V8z",
  awaiting_approval: "M4 21V4h14l-2 5 2 5H4",
  review: "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0m-2 5 6 6",
  ready: "M7 4l11 8-11 8z",
  waiting: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l3 2",
  done: "M4 12l5 5L20 6",
};
const LIST_STEP = 30;

export function createFactoryFloor({ React, useI18n, tx, getColumnLabel }) {
  const { createElement: h, useState, useMemo, useEffect, useLayoutEffect, useRef } = React;

  function icon(name, size = 16) {
    return h("svg", { width: size, height: size, viewBox: "0 0 24 24", fill: "none",
      stroke: "currentColor", strokeWidth: 2.2, strokeLinecap: "round", strokeLinejoin: "round",
      "aria-hidden": true }, h("path", { d: Object.hasOwn(ICONS, name) ? ICONS[name] : ICONS.waiting }));
  }

  function useDeliveryNotice(floor) {
    const last = useRef(null);
    const [notice, setNotice] = useState(null);
    useEffect(() => {
      const count = deliveries(last.current, floor);
      last.current = floor;
      if (count) setNotice({ count });
    }, [floor]);
    useEffect(() => {
      if (!notice) return;
      const timer = setTimeout(() => setNotice(null), 3100);
      return () => clearTimeout(timer);
    }, [notice]);
    return notice;
  }

  function useRoom(workers, arrivals) {
    const [page, setPage] = useState(0);
    const pages = Math.ceil(workers.length / STATIONS.length);
    const current = arrivals ? 0 : Math.max(0, Math.min(page, pages - 1));
    const prior = useRef([]);
    const seats = useMemo(() => {
      const start = current * STATIONS.length;
      return staffStations(workers.slice(start, start + STATIONS.length), prior.current);
    }, [workers, current]);
    useLayoutEffect(() => {
      prior.current = seats;
      if (current !== page) setPage(current);
    }, [seats, current, page]);
    return { seats, current, pages, setPage };
  }

  // Use the two striped exits. Fade between the workshop door and the
  // chair aisle so a character never walks over the wall between scenes.
  function walkBetweenRooms(person, from, to, scene) {
    const leaving = to.room === "lounge";
    const station = leaving ? from.slot : to.slot;
    const seat = leaving ? to.slot : from.slot;
    const map = scene.querySelector(".kf-map").getBoundingClientRect();
    const lounge = scene.querySelector(".kf-lounge").getBoundingClientRect();
    const left = [1, 3, 6].includes(station);
    const aisle = [
      [[56, 67]], [[17, 54]], [[60, 57], [56, 67]], [[29, 46], [17, 54]],
      [], [[38, 63], [49, 61], [56, 67]], [[48, 28], [35, 40], [17, 54]],
    ][station];
    const exit = left ? [[12, 58], [8, 62, 0]] : [[66, 84], [70, 88, 0]];
    const [x, y] = SEATS[seat];
    const step = x > 50 ? -6 : 6;
    const locate = (room, [u, v, opacity = 1]) => ({
      x: room.left + room.width * u / 100, y: room.top + room.height * v / 100, opacity,
    });
    const route = [
      ...[STATIONS[station], ...aisle, ...exit].map(point => locate(map, point)),
      locate(lounge, [x + step * 1.5, y + 5, 0]), locate(lounge, [x + step, y + 4]), locate(lounge, [x, y]),
    ];
    if (!leaving) route.reverse();
    const end = route.at(-1);
    const frames = route.map((point, i) => {
      const next = route[i + 1] || point;
      return { translate: (point.x - end.x) + "px " + (point.y - end.y) + "px",
        opacity: point.opacity, "--kf-facing": next.x < point.x ? "-1" : "1" };
    });
    person.dataset.walking = "";
    const walk = person.animate(frames, { duration: 330 * (frames.length - 1) });
    walk.onfinish = walk.oncancel = () => { delete person.dataset.walking; };
  }

  function useWalks(scene, workshop, lounge, paused) {
    const positions = useRef(new Map());
    useLayoutEffect(() => {
      const next = new Map();
      for (const person of scene.current.querySelectorAll("[data-worker]")) {
        const { worker, room, slot } = person.dataset;
        const prior = positions.current.get(worker);
        const place = { room, slot: Number(slot) };
        next.set(worker, place);
        if (paused && person.hasAttribute("data-walking")) {
          for (const animation of person.getAnimations()) animation.cancel();
          delete person.dataset.walking;
        }
        if (!paused && person.animate && prior && prior.room !== room) {
          walkBetweenRooms(person, prior, place, scene.current);
        }
      }
      positions.current = next;
    }, [scene, workshop, lounge, paused]);
  }

  function Scene({ floor, open, focus, onFocus, text, describe, notice, empty }) {
    const [names, setNames] = useState(true);
    const [paused, setPaused] = useState(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    // Keep the room order stable during a shift. On a quiet board, let
    // people see their team immediately, even in a short dashboard window.
    const [loungeFirst] = useState(() => !floor.active.length && floor.resting.length > 0);
    const scene = useRef(null);
    const previous = useRef(null);
    const crew = useMemo(() => arrangeCrew(floor, previous.current), [floor]);
    const moved = (from, to) => from?.some(w => w.name === to[0]?.name);
    const workshop = useRoom(crew.active, moved(previous.current?.resting, crew.active));
    const lounge = useRoom(crew.resting, moved(previous.current?.active, crew.resting));
    useLayoutEffect(() => { previous.current = crew; }, [crew]);
    useWalks(scene, workshop.seats, lounge.seats, paused);

    function control(label, symbol, click, disabled = false) {
      return h("button", { type: "button", className: "kf-control", title: label, "aria-label": label,
        disabled, onClick: click }, icon(symbol, 17));
    }

    function pager({ pages, current, setPage }, resting) {
      if (pages <= 1) return null;
      const back = resting ? text("prevSeats", "Previous seats") : text("previous", "Previous workers");
      const forward = resting ? text("nextSeats", "Next seats") : text("next", "Next workers");
      return h("div", { className: "kf-pages kf-hud" },
        control(back, "left", () => setPage(current - 1), current === 0),
        text("crewPage", "{page} / {pages}", { page: current + 1, pages }),
        control(forward, "right", () => setPage(current + 1), current + 1 === pages));
    }

    function person(worker, index, resting) {
      const [x, y] = (resting ? SEATS : STATIONS)[index];
      const position = { left: x + "%", top: y + "%" };
      if (!worker) return resting && h("span", {
        key: index, className: "kf-worker kf-seat", "aria-hidden": true, style: position,
      }, h("span", { className: "kf-figure" }));
      const { name, running, cards } = worker;
      const card = running || cards[0];
      const label = resting ? [card ? describe(card) : name, text("rest", "On break")].join(" · ") : describe(card);
      const uniform = crew.uniforms.get(name);
      // Atlas rows 0–6 operate tools, row 7 has one seated pose per
      // uniform plus an empty seat. Rows 8–14 are the walk cycles.
      const style = { ...position, "--kf-uniform": uniform, "--kf-delay": -index * .29 + "s" };
      return h(card ? "button" : "span", {
        ...(card ? { type: "button", onClick: () => open(card.task.id) } : { role: "img" }),
        key: name, title: label, "aria-label": label, className: "kf-worker", style,
        "data-worker": name, "data-slot": index, "data-room": resting ? "lounge" : "workshop",
        "data-status": card?.status, "data-highlight": focus === name, ...onFocus(name),
      },
      h("span", { className: "kf-ring" }),
      h("span", { className: "kf-figure" }),
      h("span", { className: "kf-tag", "aria-hidden": true },
        icon(card?.status || "coffee", 14), h("span", null, name)));
    }

    const count = text("working", "{n} working", { n: crew.active.length });
    const breaks = text("breakRoom", "Break room · {n} resting", { n: crew.resting.length });
    return h("div", { className: "kf-scene", ref: scene, "data-lounge-first": loungeFirst, "data-paused": paused, "data-names": names },
      h("div", { className: "kf-map", role: "group", "aria-label": count },
        workshop.seats.map((worker, i) => person(worker, i, false)),
        h("div", { className: "kf-live kf-hud" }, icon("crew", 19), count,
          h("button", {
            type: "button", className: "kf-jump", title: text("jump", "Go to break room"),
            onClick: () => scene.current.querySelector(".kf-lounge").scrollIntoView({
              behavior: paused ? "instant" : "smooth", block: "nearest",
            }),
          }, icon("coffee", 16), text("resting", "{n} resting", { n: crew.resting.length }))),
        h("div", { className: "kf-controls kf-hud" },
          control(names ? text("hide", "Hide worker names") : text("show", "Show worker names"), "names", () => setNames(!names)),
          control(paused ? text("play", "Play animations") : text("pause", "Pause animations"), paused ? "play" : "pause", () => setPaused(!paused))),
        pager(workshop, false),
        h("div", { role: "status", className: "kf-message" },
          notice ? h("span", { className: "kf-delivery" }, icon("crate", 19),
            text("packed", "+{n} packed", { n: notice.count })) :
            !crew.active.length ? h("span", { className: "kf-hud" }, empty) : null)
      ),
      h("div", { className: "kf-lounge", role: "group", "aria-label": breaks },
        lounge.seats.map((worker, i) => person(worker, i, true)),
        h("div", { className: "kf-live kf-hud" }, icon("coffee", 18), breaks),
        pager(lounge, true))
    );
  }

  return function FactoryFloor({ columns, board, search, assigneeFilter, tenantFilter, onOpen, filter, setFilter }) {
    const { t } = useI18n();
    const text = (key, fallback, vars) => tx(t, "floor." + key, fallback, vars);
    const assignee = task => task.assignee || tx(t, "unassigned", "Unassigned");
    const title = task => task.title || task.id;
    const describe = ({ task, status }) => [assignee(task), getColumnLabel(t, status), title(task)].join(" · ");
    const [limit, setLimit] = useState(LIST_STEP);
    useEffect(() => {
      if (filter === "archived" && !columns.some(c => c.name === filter)) setFilter("");
    }, [columns, filter, setFilter]);
    const [focus, setFocus] = useState(null);
    const onFocus = name => ({
      onMouseEnter: () => setFocus(name), onMouseLeave: () => setFocus(null),
      onFocus: () => setFocus(name), onBlur: () => setFocus(null),
    });
    const floor = useMemo(() => {
      const query = search.trim().toLowerCase();
      const profiles = tenantFilter ? [] : (board.assignees || []).filter(name => (
        (!assigneeFilter || name === assigneeFilter) && (!query || name.toLowerCase().includes(query))
      ));
      return floorState(columns, profiles, board.columns);
    }, [columns, board, search, assigneeFilter, tenantFilter]);
    const notice = useDeliveryNotice(floor);
    const visible = useMemo(() => {
      if (!filter) return floor.cards;
      if (filter === "unassigned") return floor.cards.filter(c => !c.task.assignee && c.status !== "archived");
      return floor.cards.filter(c => c.status === filter);
    }, [filter, floor]);
    const none = text("noCards", "No cards in this view");
    const empty = !floor.cards.length ? none : !floor.total ? text("history", "Archived cards only")
      : !floor.workers.length ? text("noCrew", "No workers assigned") : text("standby", "No cards in progress");
    const completed = text("completed", "{done} / {total} done", { done: floor.done, total: floor.total });

    return h("section", { className: "hermes-kanban-floor", "aria-label": text("title", "Factory floor") },
      h("div", { className: "kf-layout" },
        h(Scene, { floor, open: onOpen, focus, onFocus, text, describe, notice, empty }),
        h("aside", { className: "kf-rail" },
          h("div", { className: "kf-orders" },
            h("div", { className: "kf-summary" },
              h("div", { className: "kf-heading" },
                h("h2", null, text("orders", "Work orders")),
                h("span", null, icon("crate"), completed)),
              h("progress", { value: floor.done, max: floor.total || 1, "aria-label": completed }),
              h("select", {
                "aria-label": text("filters", "Filter work orders"), value: filter,
                onChange: event => { setFilter(event.target.value); setLimit(LIST_STEP); },
              },
              h("option", { value: "" }, text("all", "All cards") + " · " + floor.cards.length),
              columns.map(col => h("option", { key: col.name, value: col.name }, getColumnLabel(t, col.name) + " · " + col.tasks.length)),
              h("option", { value: "unassigned" }, tx(t, "unassigned", "Unassigned") + " · " + floor.unassigned))),
            h("div", { className: "kf-list", key: filter },
              !visible.length && h("p", null, none),
              visible.slice(0, limit).map(card => {
                const { task, status } = card;
                return h("button", {
                  type: "button", className: "kf-order", key: task.id, "data-status": status,
                  "data-highlight": !!task.assignee && focus === task.assignee,
                  title: describe(card), onClick: () => onOpen(task.id), ...onFocus(task.assignee),
                },
                h("span", { className: "kf-symbol" }, icon(status, 17)),
                h("span", { className: "kf-info" },
                  h("span", { className: "kf-owner" }, h("strong", null, assignee(task)), h("span", null, getColumnLabel(t, status))),
                  h("span", { className: "kf-title" }, title(task))),
                icon("right", 14));
              }),
              visible.length > limit && h("button", { type: "button", className: "kf-more",
                onClick: () => setLimit(limit + LIST_STEP) }, text("more", "Show more cards")))
          )
        )
      )
    );
  };
}
