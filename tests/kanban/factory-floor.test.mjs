import assert from "node:assert/strict";
import { test } from "node:test";
import { floorState, deliveries, staffStations, arrangeCrew } from "../../runtime/kanban-plugin/factory-floor.mjs";

function board(columns) {
  return Object.entries(columns).map(([name, tasks]) => ({ name, tasks }));
}

function task(id, assignee, status) {
  return Object.freeze({ id, title: "Task " + id, assignee, status });
}

test("a profile occupies one workstation, led by its running card, without losing other work", () => {
  const older = task("1", "builder", "done");
  const ready = task("2", "builder", "ready");
  const running = task("3", "builder", "running");
  const another = task("4", "builder", "running");
  const result = floorState(board({
    done: [older], ready: [ready], running: [running, another]
  }));
  assert.equal(result.workers.length, 1);
  assert.equal(result.workers[0].name, "builder");
  assert.equal(result.workers[0].cards[0].task, running);
  assert.deepEqual(result.workers[0].cards.map(c => c.task.id), ["3", "4", "2", "1"]);
  assert.equal(result.working, 1);
  assert.equal(result.done, 1);
  assert.equal(result.total, 4);
});

test("an approval is distinct from a blocked card even though both are stored as blocked", () => {
  const result = floorState(board({
    blocked: [task("1", "qa", "blocked")],
    awaiting_approval: [task("2", "lead", "blocked")],
    scheduled: [task("3", "qa", "scheduled")],
    review: [task("4", "artist", "review")],
    custom: [task("5", "lead", "custom")]
  }));
  assert.deepEqual(result.cards.map(c => c.status), ["awaiting_approval", "blocked", "review", "scheduled", "custom"]);
  assert.equal(result.working, 0);
  assert.equal(result.workers.length, 3);
  assert.equal(result.workers[0].cards[0].task.id, "2");
});

test("unowned work stays in the task list, archived cards never staff a station or inflate completion", () => {
  const result = floorState(board({
    ready: [task("1", null, "ready"), task("2", "", "ready")],
    done: [task("3", "__proto__", "done")],
    archived: [task("4", "retired", "archived"), task("5", "__proto__", "archived")]
  }));
  assert.deepEqual(result.workers.map(w => w.name), ["__proto__"]);
  assert.equal(result.workers[0].cards.length, 1);
  assert.equal(result.cards.length, 5);
  assert.equal(result.total, 3);
  assert.equal(result.done, 1);
  assert.equal(result.unassigned, 2);
});

test("an empty filter is empty and a busy board keeps every worker and card", () => {
  const empty = floorState(board({ running: [], done: [] }));
  assert.deepEqual(empty.workers, []);
  assert.equal(empty.total, 0);
  const many = Array.from({ length: 73 }, (_, i) => task(String(i), "worker-" + i, "running"));
  assert.equal(floorState(board({ running: many })).workers.length, 73);
});

test("a delivery celebration requires a real transition from open to done", () => {
  const before = floorState(board({
    running: [task("1", "a", "running"), task("2", "b", "running")],
    done: [task("3", "b", "done")], archived: [task("4", "c", "archived")]
  }));
  const after = floorState(board({
    done: ["1", "2", "3", "4", "5"].map(id => task(id, "a", "done"))
  }));
  assert.equal(deliveries(null, after), 0);
  assert.equal(deliveries(before, after), 2);
  assert.equal(deliveries(after, after), 0);
  assert.equal(deliveries(after, before), 0);
});

test("a worker keeps the same workstation when another task takes priority", () => {
  const builder = { name: "builder" }, designer = { name: "artist" }, newArrival = { name: "qa" };
  const original = staffStations([builder, designer]);
  const refreshed = { name: "artist", cards: [{ task: { id: 2 } }] };
  const changed = staffStations([refreshed, newArrival], original);
  assert.equal(changed[0], newArrival);
  assert.equal(changed[1], refreshed);
  assert.equal(changed.filter(Boolean).length, 2);
});

test("only a running assignment puts a person on the floor, even with queued, blocked or completed work", () => {
  const result = floorState(board({
    running: [task("1", "maker", "running"), task("2", null, "running")],
    ready: [task("3", "maker", "ready"), task("4", "artist", "ready")],
    blocked: [task("5", "tester", "blocked")],
    done: [task("6", "producer", "done")],
    review: [task("7", "reviewer", "review")],
    awaiting_approval: [task("8", "lead", "blocked")],
  }), ["maker", "artist", "sound", "sound", ""]);
  assert.deepEqual(result.active.map(w => w.name), ["maker"]);
  assert.deepEqual(result.resting.map(w => w.name), ["lead", "tester", "reviewer", "artist", "producer", "sound"]);
  assert.equal(result.resting.at(-1).cards.length, 0);
  assert.equal(result.total, 8);
  assert.equal(result.unassigned, 1);
});

test("finishing the last running card moves its owner to the break room until new work starts", () => {
  const snapshots = [["running", "running"], ["done", "running"], ["done", "ready"], ["done", "running"]].map(states => {
    const columns = { done: [], running: [], ready: [] };
    states.forEach((state, i) => columns[state].push(task(String(i), "maker", state)));
    return floorState(board(columns), ["maker", "artist"]);
  });
  assert.deepEqual(snapshots.map(s => s.active.length), [1, 1, 0, 1]);
  assert.deepEqual(snapshots.map(s => s.resting.length), [1, 1, 2, 1]);
  assert.deepEqual(snapshots.map(s => s.workers.length), [2, 2, 2, 2]);
  assert.equal(snapshots[2].resting[0].cards[0].status, "ready");
});

test("a search can narrow work orders without putting a working profile on break", () => {
  const busy = task("1", "qa", "running");
  const match = task("2", "qa", "done");
  const all = board({ running: [busy,task("3","designer","running")], done: [match] });
  const result = floorState(board({ running: [], done: [match] }), [], all);
  assert.deepEqual(result.active.map(w => w.name), ["qa"]);
  assert.equal(result.active[0].running.task, busy);
  assert.equal(result.resting.length, 0);
  assert.deepEqual(result.cards.map(c => c.task), [match]);
  assert.equal(result.total, 1);
});

test("changing rooms keeps the worker's appearance and gives the arrival a visible place even in a full room", () => {
  const profiles = Array.from({ length: 22 }, (_, i) => "person-" + i);
  const setup = running => floorState(board({
    running: running.map(name => task("r-" + name, name, "running")),
    ready: [task("1", profiles[12], "ready")],
  }), profiles);
  const initial = arrangeCrew(setup([profiles[20], profiles[14]]));
  const refreshed = arrangeCrew(setup([profiles[14]]), initial);
  const back = arrangeCrew(setup([profiles[14], profiles[20]]), refreshed);
  assert.equal(new Set(initial.uniforms.values()).size, 7);
  assert.equal(refreshed.resting[0].name, profiles[20]);
  assert.equal(refreshed.resting.length, 21);
  assert.equal(back.active[0].name, profiles[20]);
  for (const name of profiles) {
    assert.equal(initial.uniforms.get(name), refreshed.uniforms.get(name));
    assert.equal(initial.uniforms.get(name), back.uniforms.get(name));
  }
});
