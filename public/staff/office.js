(function () {
  "use strict";
  const $ = (selector, scope = document) => scope.querySelector(selector);
  const workspace = $("#workspace");
  const officeMessage = $("#office-message");
  let records;
  let page = "fees";
  let selectedId = "";
  let pendingPayment;
  let saving = false;
  const encode = value => String(value ?? "").replace(/[&<>"']/g, character => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[character]);
  const money = value => "NPR " + Number(value).toLocaleString("en-IN", {maximumFractionDigits: 2});
  const localDate = () => new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Kathmandu", year: "numeric", month: "2-digit", day: "2-digit"
  }).format(new Date());
  const studentLabel = student => `${student.name} · ${student.className} · ${student.studentId}`;
  const selectedStudent = () => records.students.find(student => student.studentId === selectedId);
  const studentFees = () => records.fees.filter(fee => fee.studentId === selectedId);
  const studentResults = () => records.results.filter(result => result.studentId === selectedId);
  const outstanding = fee => Math.round((Number(fee.amount) - Number(fee.paid)) * 100) / 100;
  const normalizeId = value => value.trim().replace(/[०-९]/g, digit => String("०१२३४५६७८९".indexOf(digit))).toUpperCase();

  function message(node, content = "", isError = false) {
    node.textContent = content;
    node.classList.toggle("error", isError);
  }

  async function request(path, body) {
    let response;
    try {
      response = await fetch("/api/staff/" + path, {
        method: body === undefined ? "GET" : "POST",
        headers: body === undefined ? {} : {"Content-Type": "application/json"},
        body: body === undefined ? undefined : JSON.stringify(body),
        credentials: "same-origin", cache: "no-store"
      });
    } catch {
      throw new Error("The school server could not be reached. Check the connection and try again.");
    }
    const result = await response.json().catch(() => null);
    if (!response.ok || !result) {
      const problem = new Error(result?.error || "The school service is unavailable. Check that the school server is running.");
      problem.status = response.status;
      throw problem;
    }
    return result;
  }

  function showLogin(text = "", isError = false) {
    records = null;
    pendingPayment = null;
    selectedId = "";
    workspace.replaceChildren();
    $("#loading").hidden = true;
    $("#office").hidden = true;
    $("#logout").hidden = true;
    $("#login-section").hidden = false;
    $("#login-form").reset();
    message($("#login-message"), text, isError);
  }

  async function loadRecords() {
    records = await request("data");
    if (!selectedStudent()) selectedId = records.students[0]?.studentId || "";
    $("#loading").hidden = true;
    $("#login-section").hidden = true;
    $("#office").hidden = false;
    $("#logout").hidden = false;
    render();
  }

  function reportIssue(error) {
    if (error.status === 401) {
      showLogin("Please sign in to continue.");
    } else {
      message(officeMessage, error.message, true);
    }
  }

  function renderRoster(filter = "") {
    const found = records.students.filter(student => studentLabel(student).toLowerCase().includes(filter.trim().toLowerCase()));
    return found.length ? `<ul class="list">${found.map(student => `
      <li class="item"><div><strong>${encode(student.name)}</strong>
        <p class="meta">${encode(student.studentId)} · ${encode(student.className)} · Roll ${encode(student.roll)}</p></div>
        <button class="link" data-open="${encode(student.studentId)}" type="button" aria-label="Open fee ledger for ${encode(student.name)}">Fees →</button>
      </li>`).join("")}</ul>` : `<p class="empty">${filter ? "No students match your search." : "No students registered yet."}</p>`;
  }

  function studentsView() {
    return `<div class="grid">
      <section class="card"><h2>Register a student</h2>
       <form class="form" data-operation="students">
        <div><label for="studentId">Student ID</label><input id="studentId" name="studentId" required maxlength="50" autocomplete="off"></div>
        <div><label for="studentName">Full name</label><input id="studentName" name="name" required maxlength="100" autocomplete="off"></div>
        <div class="row"><div><label for="className">Class</label><input id="className" name="className" required maxlength="40"></div>
         <div><label for="roll">Roll number</label><input id="roll" name="roll" required maxlength="20"></div></div>
        <div><label for="pin">Family PIN</label><input id="pin" name="pin" type="password" inputmode="numeric" pattern="[0-9०-९]{4,12}" minlength="4" maxlength="12" autocomplete="new-password" required aria-describedby="pin-help">
         <span class="field-help" id="pin-help">Use 4 to 12 digits. Give this PIN and the student ID to the guardian privately.</span></div>
        <div><label for="guardianPhone">Guardian WhatsApp number (optional)</label><input id="guardianPhone" name="guardianPhone" type="tel" placeholder="+97798XXXXXXXX" aria-describedby="guardian-help" autocomplete="off">
         <span class="field-help" id="guardian-help">Include the country code. This number will be able to request the child’s fee balance.</span>
         <label class="check" id="verified-wrap" hidden><input type="checkbox" id="guardian-verified">I confirmed this number belongs to the guardian.</label></div>
        <button class="primary">Register student</button>
       </form>
      </section>
      <section class="card stack"><h2>Students (${records.students.length})</h2>
       <div><label for="roster-search">Find a student</label><input id="roster-search" type="search" placeholder="Search by name, ID or class"></div>
       <div id="roster">${renderRoster()}</div>
      </section></div>`;
  }

  function studentPicker() {
    if (!records.students.length) return `<section class="card"><h2>No students yet</h2><p class="support">Register a student to open their records.</p><button class="primary" type="button" data-page="students">Register a student</button></section>`;
    return `<div class="card"><label for="selected-student">Student</label>
      <select id="selected-student">${[...records.students].sort((a,b) => a.name.localeCompare(b.name)).map(student =>
        `<option value="${encode(student.studentId)}" ${student.studentId === selectedId ? "selected" : ""}>${encode(studentLabel(student))}</option>`).join("")}</select></div>`;
  }

  function feeDesk() {
    const picker = studentPicker();
    if (!selectedStudent()) return picker;
    const fees = studentFees();
    const open = fees.filter(fee => outstanding(fee) > 0);
    const payments = records.payments.filter(payment => payment.studentId === selectedId)
      .sort((a,b) => b.date.localeCompare(a.date) || Number(b.id) - Number(a.id));
    const feeTitles = new Map(fees.map(fee => [String(fee.id), fee.title]));
    const total = fees.reduce((sum, fee) => sum + Number(fee.amount), 0);
    const paid = fees.reduce((sum, fee) => sum + Number(fee.paid), 0);
    return `<div class="stack">${picker}<div class="grid"><div class="stack">
      <section class="card"><h2>Assign a fee</h2><form class="form" data-operation="fees">
       <div><label for="fee-title">Fee title</label><input name="title" id="fee-title" required maxlength="120" placeholder="e.g. November tuition"></div>
       <div><label for="fee-amount">Amount (NPR)</label><input name="amount" id="fee-amount" type="number" inputmode="decimal" min="0.01" step="0.01" required></div>
       <button class="primary">Assign fee</button></form></section>
      <section class="card"><h2>Record a payment</h2>${open.length ? `<form class="form" data-operation="payments">
       <div><label for="fee">Fee</label><select id="fee" name="feeId">${open.map(fee => `<option value="${encode(fee.id)}">${encode(fee.title)} · ${money(outstanding(fee))} due</option>`).join("")}</select></div>
       <div class="row"><div><label for="payment-amount">Payment (NPR)</label><input id="payment-amount" name="amount" type="number" inputmode="decimal" min="0.01" step="0.01" max="${outstanding(open[0])}" required></div>
        <div><label for="paid-on">Paid on</label><input type="date" id="paid-on" name="date" required value="${localDate()}"></div></div>
       <button class="primary">Record payment</button></form>` : `<p class="empty">No fees awaiting payment for this student.</p>`}</section>
      </div><div class="stack"><section class="card"><h2>Fee ledger</h2>
       <div class="fee-summary"><div><span class="meta">Balance due</span><strong>${money(total-paid)}</strong></div><div><span class="meta">Total paid</span><strong>${money(paid)}</strong></div></div>
       ${fees.length ? `<ul class="list">${fees.map(fee => `<li class="item"><div><strong>${encode(fee.title)}</strong><p class="meta">Charged ${money(fee.amount)} · Paid ${money(fee.paid)}</p></div><b class="amount">${money(outstanding(fee))}</b></li>`).join("")}</ul>` : `<p class="empty">No fees assigned yet.</p>`}</section>
       <section class="card"><h2>Payment history</h2>${payments.length ? `<ul class="list">${payments.map(payment =>
         `<li class="item"><div><strong>${encode(feeTitles.get(String(payment.feeId)) || "Fee")}</strong><p class="meta">${encode(payment.date)}</p></div><b class="amount">${money(payment.amount)}</b></li>`).join("")}</ul>` : `<p class="empty">No payments recorded yet.</p>`}</section>
      </div></div></div>`;
  }

  function noticesView() {
    return `<div class="grid"><section class="card"><h2>Publish a notice</h2><p class="support">Families can read published notices on the parent portal.</p>
      <form class="form" data-operation="notices">
       <div><label for="notice-title">Title</label><input id="notice-title" name="title" required maxlength="150"></div>
       <div class="row"><div><label for="category">Category</label><select id="category" name="category"><option>General</option><option>Fees</option><option>Exams</option><option>Holiday</option><option>Event</option></select></div>
        <div><label for="notice-date">Notice date</label><input type="date" id="notice-date" name="date" value="${localDate()}" required></div></div>
       <div><label for="body">Message</label><textarea id="body" name="body" rows="5" required maxlength="4000" placeholder="Write the details for families"></textarea></div>
       <button class="primary">Publish notice</button></form></section>
      <section class="card"><h2>Published notices</h2>${records.notices.length ? `<ul class="list">${[...records.notices].sort((a,b)=>b.date.localeCompare(a.date)).map(notice =>
        `<li><strong>${encode(notice.title)}</strong><p class="meta">${encode(notice.date)} · ${encode(notice.category)}</p><p class="plain-text compact">${encode(notice.body)}</p></li>`).join("")}</ul>` :
        `<p class="empty">The school has not published a notice yet.</p>`}</section></div>`;
  }

  function subjectRow() {
    return `<div class="subject">
      <div><label>Subject<input name="subject-name" required maxlength="100"></label></div>
      <div><label>Score<input name="subject-score" type="number" step="0.01" min="0" required inputmode="decimal"></label></div>
      <div><label>Full marks<input name="subject-max" type="number" step="0.01" min="0.01" value="100" required inputmode="decimal"></label></div>
      <button type="button" class="secondary" data-remove aria-label="Remove subject">×</button></div>`;
  }

  function resultsView() {
    const picker = studentPicker();
    if (!selectedStudent()) return picker;
    const results = studentResults().sort((a,b)=>b.date.localeCompare(a.date));
    return `<div class="stack">${picker}<div class="grid">
      <section class="card"><h2>Publish a mark sheet</h2><form class="form" data-operation="results">
       <div><label for="exam">Exam name</label><input id="exam" name="exam" required maxlength="150" placeholder="e.g. First term examination"></div>
       <div><label for="result-date">Result date</label><input type="date" name="date" id="result-date" required value="${localDate()}"></div>
       <div id="subjects">${subjectRow()}</div><button type="button" class="secondary" data-add>+ Add subject</button>
       <div><button class="primary">Publish mark sheet</button></div></form></section>
      <section class="card"><h2>Published mark sheets</h2>${results.length ? results.map(result => `
       <details><summary>${encode(result.exam)} · ${encode(result.date)}</summary><ul class="list">${result.subjects.map(subject =>
         `<li class="pair"><span>${encode(subject.name)}</span><b>${encode(subject.score)} / ${encode(subject.max)}</b></li>`).join("")}</ul></details>`).join("") :
         `<p class="empty">No results published for this student.</p>`}</section></div></div>`;
  }

  function render() {
    for (const button of $("#sections").querySelectorAll("button")) {
      if (button.dataset.page === page) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
    const views = {students: studentsView, fees: feeDesk, notices: noticesView, results: resultsView};
    workspace.innerHTML = views[page]();
  }

  function go(nextPage) {
    page = nextPage;
    message(officeMessage);
    render();
  }

  document.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button || saving) return;
    if (button.dataset.page) go(button.dataset.page);
    if (button.hasAttribute("data-open")) {
      selectedId = button.dataset.open;
      go("fees");
      $("#selected-student")?.focus();
    }
    if (button.hasAttribute("data-add")) {
      if ($("#subjects").children.length >= 30) {
        message(officeMessage, "One mark sheet can contain up to 30 subjects.", true);
        return;
      }
      $("#subjects").insertAdjacentHTML("beforeend", subjectRow());
      $("#subjects").lastElementChild.querySelector("input").focus();
    }
    if (button.hasAttribute("data-remove")) {
      const row = button.closest(".subject");
      if ($("#subjects").children.length > 1) {
        const target = row.previousElementSibling || row.nextElementSibling;
        row.remove();
        target.querySelector("input").focus();
      } else {
        message(officeMessage, "Include at least one subject.", true);
        row.querySelector("input").focus();
      }
    }
  });

  workspace.addEventListener("change", event => {
    if (event.target.id === "selected-student") {
      selectedId = event.target.value;
      message(officeMessage);
      render();
      $("#selected-student").focus();
    }
    if (event.target.id === "fee") {
      const fee = studentFees().find(item => String(item.id) === event.target.value);
      if (fee) $("#payment-amount").max = String(outstanding(fee));
    }
  });

  workspace.addEventListener("input", event => {
    if (event.target.id === "roster-search") $("#roster").innerHTML = renderRoster(event.target.value);
    if (event.target.id === "guardianPhone") {
      const supplied = Boolean(event.target.value.trim());
      $("#verified-wrap").hidden = !supplied;
      $("#guardian-verified").required = supplied;
      $("#guardian-verified").checked = false;
    }
    if (event.target.closest(".subject")) {
      const row = event.target.closest(".subject");
      row.querySelector('[name="subject-score"]').max = row.querySelector('[name="subject-max"]').value;
    }
  });

  const success = {
    students: "Student registered.", fees: "Fee assigned.", payments: "Payment recorded.",
    notices: "Notice published to the parent portal.", results: "Mark sheet published."
  };

  workspace.addEventListener("submit", async event => {
    event.preventDefault();
    if (saving) return;
    const form = event.target;
    const operation = form.dataset.operation;
    const data = Object.fromEntries(new FormData(form));
    if (operation === "fees" || operation === "results") data.studentId = selectedId;
    if (operation === "fees" || operation === "payments") data.amount = Number(data.amount);
    if (operation === "results") {
      data.subjects = Array.from(form.querySelectorAll(".subject"), row => ({
        name: $('[name="subject-name"]', row).value.trim(),
        score: Number($('[name="subject-score"]', row).value),
        max: Number($('[name="subject-max"]', row).value)
      }));
      for (const key of ["subject-name","subject-score","subject-max"]) delete data[key];
    }
    if (operation === "payments") {
      data.feeId = Number(data.feeId);
      const details = JSON.stringify(data);
      if (pendingPayment?.details !== details) {
        pendingPayment = {details, id: Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,"0")).join("")};
      }
      data.requestId = pendingPayment.id;
    }
    saving = true;
    const submit = form.querySelector('button:not([type="button"])');
    submit.disabled = true;
    try {
      await request(operation, data);
      if (operation === "payments") pendingPayment = null;
      if (operation === "students") selectedId = normalizeId(data.studentId);
      form.reset();
      message(officeMessage, success[operation]);
      try { await loadRecords(); }
      catch (error) {
        if (error.status === 401) showLogin("Saved. Sign in again to see the updated records.");
        else {
          workspace.innerHTML = '<button class="secondary" id="reload-records">Refresh records</button>';
          message(officeMessage, success[operation] + " Refresh to see the updated records.");
          $("#reload-records").addEventListener("click", () => loadRecords().catch(reportIssue));
        }
      }
    } catch (error) {
      reportIssue(error);
    } finally {
      saving = false;
      submit.disabled = false;
      if (officeMessage.textContent) officeMessage.scrollIntoView({block:"nearest"});
    }
  });

  $("#login-form").addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.target.querySelector("button");
    button.disabled = true;
    try {
      await request("login", {password: $("#password").value});
      $("#password").value = "";
      message(officeMessage);
      await loadRecords();
    } catch (error) {
      message($("#login-message"), error.message, true);
    } finally { button.disabled = false; }
  });

  $("#logout").addEventListener("click", async () => {
    if (saving) return;
    try {
      await request("logout", {});
      showLogin("You have signed out.");
      $("#password").focus();
    } catch (error) { reportIssue(error); }
  });

  loadRecords().catch(error => showLogin(error.status === 401 ? "" : error.message, error.status !== 401));
})();
