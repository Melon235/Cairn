
// Appended only to a temporary copy of the upstream Node harness.
for (const status of [201, 503]) {
  test("G7 native " + status, {timeout: 2500}, async () => {
    let posts = 0, cancellations = 0, hungBody, signal;
    const {elements, controller} = makeTestControllerHarness(async (url, init = {}) => {
      if (url.startsWith("./api/v1/status")) return okStatusResponse();
      if (init.method === "DELETE") return new Response(null, {status: 204});
      assert.equal(init.method, "POST");
      if (++posts === 2) {
        signal = init.signal;
        // A real Response. No patched json() or automatic propagation of fetch abort.
        hungBody = new ReadableStream({
          start(c) { c.enqueue(new TextEncoder().encode('{"partial":')); },
          cancel() { cancellations++; },
        });
        return new Response(hungBody, {status, headers: {"Content-Type": "application/json"}});
      }
      return Response.json({
        session_id: "web_" + String(posts).padStart(32, "0"), client_kind: "web",
        created_at: "2026-11-30T00:00:00Z", expires_at: "2026-11-30T01:00:00Z",
      }, {status: 201});
    }, {sessionTimeoutMs: 90});
    try {
      await controller.init();
      assert.ok(controller.getState().sessionId);
      const started = performance.now();
      await controller.newSession();
      const elapsedMs = Math.round(performance.now() - started);
      const cleared = controller.getState().sessionId === null && !elements.newSessionBtn.disabled;
      const timedOut = elements.invocationBanner.textContent.includes("SESSION_REQUEST_TIMEOUT");
      await controller.newSession();
      const recovered = controller.getState().sessionId === "web_" + "3".padStart(32, "0");
      console.log(JSON.stringify({status, elapsedMs, cleared, timedOut, recovered,
        cancellations, aborted: signal.aborted, locked: hungBody.locked}));
      assert.ok(elapsedMs >= 60 && elapsedMs < 1500);
      assert.ok(cleared && timedOut && recovered && signal.aborted);
      assert.equal(cancellations, 1);
      assert.equal(hungBody.locked, false);
    } finally {
      controller.dispose();
    }
  });
}
