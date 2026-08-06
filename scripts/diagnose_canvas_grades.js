// Paste this into the browser console on a Canvas course page to find out what
// Canvas will and will not hand over. It reads only, changes nothing, and prints
// the shape of the answer rather than your actual scores.
//
//   1. Open the course page
//   2. F12, Console tab
//   3. Paste this, press Enter
//   4. Copy the output
//
// Nothing here is sent anywhere. It is the same requests the extension makes.

(async () => {
  const courseId = (location.pathname.match(/\/courses\/(\d+)/) || [])[1];
  const out = (...a) => console.log("[diagnose]", ...a);

  if (!courseId) {
    out("not on a course page. Open a /courses/<id> URL first.");
    return;
  }

  out("course id:", courseId, "on", location.hostname);

  async function get(path) {
    const started = Date.now();
    try {
      const resp = await fetch(path, {
        headers: { Accept: "application/json" },
        credentials: "same-origin",
      });
      const ms = Date.now() - started;
      let body = await resp.text();
      if (body.startsWith("while(1);")) body = body.slice("while(1);".length);

      let parsed = null;
      let parseError = null;
      try {
        parsed = JSON.parse(body);
      } catch (e) {
        parseError = e.message;
      }

      return { ok: resp.ok, status: resp.status, ms, parsed, parseError, raw: body.slice(0, 200) };
    } catch (e) {
      return { ok: false, status: 0, error: e.message };
    }
  }

  const groups = await get(
    `/api/v1/courses/${courseId}/assignment_groups?include[]=assignments&include[]=submission&per_page=100`
  );
  out("assignment_groups ->", groups.status, groups.error || "");
  if (groups.parseError) out("  could not parse:", groups.parseError, groups.raw);
  if (Array.isArray(groups.parsed)) {
    out(`  ${groups.parsed.length} groups`);
    groups.parsed.forEach((g) => {
      const assignments = g.assignments || [];
      const withSubmission = assignments.filter((a) => a.submission).length;
      const scored = assignments.filter(
        (a) => a.submission && a.submission.score !== null && a.submission.score !== undefined
      ).length;
      const withPoints = assignments.filter((a) => Number(a.points_possible)).length;
      out(
        `  "${g.name}" weight=${g.group_weight} assignments=${assignments.length} ` +
          `withSubmissionField=${withSubmission} scored=${scored} withPoints=${withPoints}`
      );
    });
    const totalWeight = groups.parsed.reduce((s, g) => s + (Number(g.group_weight) || 0), 0);
    out("  weights add up to:", totalWeight, totalWeight === 0 ? "(points based course)" : "");
  } else if (groups.parsed) {
    out("  not an array. Canvas said:", JSON.stringify(groups.parsed).slice(0, 300));
  }

  const enrollments = await get(
    `/api/v1/courses/${courseId}/enrollments?user_id=self&type[]=StudentEnrollment`
  );
  out("enrollments ->", enrollments.status, enrollments.error || "");
  if (Array.isArray(enrollments.parsed)) {
    out(`  ${enrollments.parsed.length} enrollment(s)`);
    enrollments.parsed.forEach((e) => {
      const g = e.grades || {};
      out(
        `  type=${e.type} current_score=${g.current_score} current_grade=${g.current_grade}`
      );
    });
  } else if (enrollments.parsed) {
    out("  not an array. Canvas said:", JSON.stringify(enrollments.parsed).slice(0, 300));
  }

  out("done. Copy everything above.");
})();
