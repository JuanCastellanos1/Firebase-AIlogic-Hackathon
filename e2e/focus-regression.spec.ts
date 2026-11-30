/**
 * Deterministic regression for the accept-focus commit ordering of the real `src/Handover.tsx`
 * (verification §31).
 *
 * The component is mounted unchanged through a route-fulfilled page (harness:
 * `e2e/fixtures/handover-focus-harness.tsx`), and the test forces an order the application itself
 * can produce: the accepted task is committed while the acceptance feedback is still `pending`, so
 * the surviving `Resolve task` trigger mounts disabled; the confirmed feedback then enables it.
 * The surviving own trigger must end up focused once the flow is confirmed.
 *
 * It is the in-repository version of the frozen outside-root RED fixture; the ordering, commits and
 * final assertion are the same.
 */
import { expect, test } from "@playwright/test";
import {
  createUser,
  integerField,
  newTitle,
  openSession,
  publishCardsViaUi,
  readTask,
  resetEmulator,
  signIn,
  stringField,
  taskIdsOf,
  waitForHandover,
} from "./support";

const HARNESS_HTML = `<!doctype html>
<html lang="en">
  <body>
    <div id="root"></div>
    <script type="module" src="/e2e/fixtures/handover-focus-harness.tsx"></script>
  </body>
</html>
`;

test("accepted task committed while accept feedback is pending must not strand focus", async ({ page }) => {
  await page.route("**/__handover-focus-harness.html", (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: HARNESS_HTML }),
  );
  await page.goto("/__handover-focus-harness.html");

  const accept = page.getByRole("button", { name: "Accept task: Fixture task" });
  const resolve = page.getByRole("button", { name: "Resolve task: Fixture task" });
  await expect(accept).toBeVisible();

  // Real keyboard activation of the real accept control, as in the accessibility spec.
  await accept.focus();
  await page.keyboard.press("Enter");

  // Commit 1: the component's own pending feedback (what App.tsx renders while awaiting the server).
  await page.evaluate(() => {
    window.__fixture.commit({
      feedback: { taskId: "fixture-task-1", tone: "pending", message: "Sending" },
    });
  });
  await expect(accept).toBeDisabled();

  // Commit 2: the accepted task is committed while the feedback is still pending, so the surviving
  // trigger mounts disabled. This is the ordering that stranded focus on BODY.
  await page.evaluate(() => {
    window.__fixture.commit({ tasks: [window.__fixture.acceptedTask] });
  });
  await expect(resolve).toBeDisabled();
  await expect(accept).toHaveCount(0);
  // Let this commit's effects run before the enabling commit, so the two commits stay ordered.
  await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => done())));

  // Commit 3: the confirmation the same flow delivers next; the trigger becomes enabled.
  await page.evaluate(() => {
    window.__fixture.commit({
      feedback: { taskId: "fixture-task-1", tone: "confirmed", message: "Accepted" },
    });
  });
  await expect(resolve).toBeEnabled();
  await page.evaluate(() => window.__fixture.settleAccept(true));

  await expect(resolve).toBeFocused();
});

test("rejected accept returns focus to the surviving open-task trigger", async ({ page }) => {
  await page.route("**/__handover-focus-harness.html", (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: HARNESS_HTML }),
  );
  await page.goto("/__handover-focus-harness.html");

  const accept = page.getByRole("button", { name: "Accept task: Fixture task" });
  const resolve = page.getByRole("button", { name: "Resolve task: Fixture task" });
  await expect(accept).toBeVisible();

  await accept.focus();
  await page.keyboard.press("Enter");

  await page.evaluate(() => {
    window.__fixture.commit({
      feedback: { taskId: "fixture-task-1", tone: "pending", message: "Sending" },
    });
  });
  await expect(accept).toBeDisabled();

  // The server rejects: the task stays open, so the accept trigger itself survives and re-enables.
  await page.evaluate(() => {
    window.__fixture.commit({
      feedback: { taskId: "fixture-task-1", tone: "error", message: "Rejected by the server." },
    });
  });
  await expect(accept).toBeEnabled();
  await page.evaluate(() => window.__fixture.settleAccept(false));

  await expect(accept).toBeFocused();
  await expect(resolve).toHaveCount(0);
});

test("an enabled open-task refresh cannot consume accept focus before its outcome", async ({ page }) => {
  await page.route("**/__handover-focus-harness.html", (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: HARNESS_HTML }),
  );
  await page.goto("/__handover-focus-harness.html");

  const accept = page.getByRole("button", { name: "Accept task: Fixture task" });
  const resolve = page.getByRole("button", { name: "Resolve task: Fixture task" });
  await accept.focus();
  await page.keyboard.press("Enter");

  // Keep the still-open trigger enabled while a read updates the queue before pending feedback.
  await page.evaluate(() => {
    window.__fixture.commit({ tasks: [{ ...window.__fixture.openTask, detail: "Refreshed detail." }] });
  });
  await expect(page.getByText("Refreshed detail.", { exact: true })).toBeVisible();
  await expect(accept).toBeEnabled();
  await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => done())));

  await page.evaluate(() => {
    window.__fixture.commit({
      feedback: { taskId: "fixture-task-1", tone: "pending", message: "Sending" },
    });
  });
  await expect(accept).toBeDisabled();

  await page.evaluate(() => {
    window.__fixture.commit({
      tasks: [window.__fixture.acceptedTask],
      feedback: { taskId: "fixture-task-1", tone: "confirmed", message: "Accepted" },
    });
    window.__fixture.settleAccept(true);
  });
  await expect(resolve).toBeEnabled();
  await expect(accept).toHaveCount(0);
  await expect(resolve).toBeFocused();
});

/**
 * Real App + emulator regression for a controlled ordering relevant to `accessibility.spec.ts:90`;
 * historical CI ordering is unproven (verification §39).
 *
 * The real Vite-served `src/session.ts` is intercepted once and served with an appended wrapper
 * around the live `readTasks` binding: the real server read runs to completion first and, only while
 * armed, that completed `Task[]` is held in-process and released on command. The wrapper keeps only
 * `[id, state, version]`; nothing is fabricated, no props are injected and production code has no
 * test path. The ordering is the one the app can produce: a refresh started before the accept
 * completes after the confirmed transition.
 */
interface ReadTasksStatus {
  readonly served: boolean;
  readonly heldCompleted: boolean;
  readonly released: boolean;
  readonly calls: number;
  readonly capture: readonly (readonly [string, string, number])[] | null;
}

interface ReadTasksControl {
  arm(): void;
  release(): void;
  status(): ReadTasksStatus;
}

declare global {
  interface Window {
    __shiftrelayReadTasksControl?: ReadTasksControl;
  }
}

/** Appended to the real transformed `src/session.ts`; the same wrapper the reviewed harness used. */
const SESSION_WRAPPER = String.raw`
;{
  const __origReadTasks = readTasks;
  const __ctl = globalThis.__shiftrelayReadTasksControl || (globalThis.__shiftrelayReadTasksControl = {
    served: false, armed: false, captured: false, heldCompleted: false, released: true,
    calls: 0, passthrough: 0, capture: null, releaseNow: null,
    arm() {
      this.armed = true; this.captured = false; this.heldCompleted = false;
      this.released = false; this.capture = null;
    },
    status() {
      return {
        served: this.served, armed: this.armed, captured: this.captured,
        heldCompleted: this.heldCompleted, released: this.released,
        calls: this.calls, passthrough: this.passthrough, capture: this.capture,
      };
    },
    release() { const fn = this.releaseNow; this.releaseNow = null; if (fn) fn(); },
  });
  __ctl.served = true;
  readTasks = async (...args) => {
    // Exactly one call is claimed before the await, so two concurrent reads cannot both hold.
    const capture = __ctl.armed === true;
    if (capture) {
      __ctl.armed = false;
      __ctl.captured = true;
      __ctl.heldCompleted = false;
      __ctl.released = false;
      __ctl.capture = null;
    }
    const value = await __origReadTasks(...args);   // the real server read completes here
    __ctl.calls += 1;
    if (capture) {
      __ctl.capture = value.map((task) => [task.id, task.state, task.version]);
      __ctl.heldCompleted = true;
      await new Promise((resolve) => { __ctl.releaseNow = resolve; });
      __ctl.released = true;
      __ctl.releaseNow = null;
    } else {
      __ctl.passthrough += 1;
    }
    return value;
  };
}
`;

test("a completed pre-accept read released after the confirmed accept must not rewind or lose focus", async ({ browser }) => {
  test.setTimeout(180_000);
  await resetEmulator();

  const outgoing = await openSession(browser, "outgoing", "stale-refresh-out");
  const title = newTitle("Stale refresh");
  await publishCardsViaUi(outgoing.page, "Synthetic private note for the stale-refresh regression; never shared.", [
    { title, detail: "Synthetic shared detail for the stale-refresh regression." },
  ]);
  const handover = await waitForHandover(outgoing.uid, title);
  const taskId = taskIdsOf(handover)[0];
  if (taskId === undefined) {
    throw new Error("published handover has no first task");
  }

  const incoming = await createUser("stale-refresh-in", "incoming");
  const context = await browser.newContext({ baseURL: "http://127.0.0.1:5173" });
  const page = await context.newPage();
  let moduleServed = false;
  await page.route("**/src/session.ts*", async (route) => {
    const response = await route.fetch();
    const body = await response.text();
    if (!/^export async function readTasks\(/m.test(body) || /^(const|let|var) readTasks\b/m.test(body)) {
      throw new Error("STOP: served session.ts no longer exposes a reassignable readTasks binding");
    }
    moduleServed = true;
    const headers = { ...response.headers() };
    delete headers["content-length"];
    await route.fulfill({ status: response.status(), headers, body: `${body}\n${SESSION_WRAPPER}` });
  });

  await signIn(page, incoming);
  const control = () => page.evaluate(() => window.__shiftrelayReadTasksControl?.status() ?? null);
  const served = await page.evaluate(
    () => window.__shiftrelayReadTasksControl?.status().served === true,
  );
  expect(moduleServed).toBe(true);
  expect(served).toBe(true);

  await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
  const before = await control();
  expect(before?.capture ?? null).toBeNull();

  await page.evaluate(() => window.__shiftrelayReadTasksControl?.arm());
  await page.getByRole("button", { name: "Refresh shared tasks" }).click();
  await expect
    .poll(() => page.evaluate(() => window.__shiftrelayReadTasksControl?.status().heldCompleted === true), {
      timeout: 10_000,
    })
    .toBe(true);

  // The held result is the ACTUAL completed server read, not a fabricated task.
  const held = await control();
  const heldTask = held?.capture?.find((entry) => entry[0] === taskId) ?? null;
  expect(heldTask).toEqual([taskId, "open", 1]);
  expect(held?.calls ?? 0).toBeGreaterThan(before?.calls ?? 0);

  const accept = page.getByRole("button", { name: `Accept task: ${title}` });
  const resolve = page.getByRole("button", { name: `Resolve task: ${title}` });
  await accept.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByText(/Accepted\. The server recorded you as owner/)).toBeVisible();
  await expect(resolve).toBeEnabled();
  await expect(resolve).toBeFocused();

  const accepted = await readTask(taskId);
  expect(stringField(accepted, "state")).toBe("accepted");
  expect(integerField(accepted, "version")).toBe(2);

  // The app's own post-accept refresh is a second real read; `/^Refresh/` matches both labels.
  await expect(page.getByRole("button", { name: /^Refresh/ })).toBeEnabled();

  // Release the completed pre-accept result after the confirmed transition and its refresh.
  await page.evaluate(() => window.__shiftrelayReadTasksControl?.release());
  expect((await control())?.released ?? false).toBe(true);

  await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => done())));
  const after = await readTask(taskId);

  // The server was never rewound; only a stale view could have been.
  expect(stringField(after, "state")).toBe("accepted");
  expect(integerField(after, "version")).toBe(2);
  // The acknowledged accepted task must not be rewound by the older read...
  await expect(resolve).toBeEnabled();
  // ...and the surviving Resolve trigger must keep focus.
  await expect(resolve).toBeFocused();
  await expect(resolve).toHaveCount(1);
  await expect(accept).toHaveCount(0);
});
