"""Exercise the three dispatcher demonstrations against the local synthetic demo."""
from pathlib import Path

from playwright.sync_api import expect


def verify_batch_switch(browser, base):
    """Keep both incident tabs open during an upload and a return to the demo."""
    context = browser.new_context()
    context.route("https://**", lambda route: route.abort())
    rider, live, orders = [context.new_page() for _ in range(3)]
    conflicts = []

    def check_response(response):
        if response.url.endswith("/api/v1/incidents") and response.status == 409:
            conflicts.append(response.status)

    for page, path in ((rider, "/rider"), (live, "/live"), (orders, "/orders")):
        page.on("response", check_response)
        page.goto(base + path)
    report = rider.get_by_text("Report an operational issue")
    inbox = live.get_by_text("Simulated rider incidents")
    expect(report).to_be_visible(timeout=30000)
    expect(inbox).to_be_visible(timeout=30000)
    sample = Path(__file__).resolve().parents[1] / "data/demo/sample_20_orders.csv"
    expect(orders.get_by_test_id("browse-csv-button")).to_be_enabled(timeout=30000)
    orders.get_by_test_id("csv-file-input").set_input_files(sample)
    with orders.expect_response(lambda r: r.url.endswith("/orders/address-review") and r.request.method == "POST") as review:
        orders.get_by_role("button", name="Review address pins").click()
    assert review.value.ok, review.value.status
    if review.value.json()["needs_review"]:
        orders.get_by_label("I reviewed these warnings", exact=False).check(timeout=20000)
    orders.get_by_test_id("confirm-upload-btn").click(timeout=20000)
    expect(orders.get_by_test_id("reset-demo-dataset-btn")).to_be_visible(timeout=30000)
    for page in (rider, live):
        expect(page.get_by_test_id("dataset-badge")).to_contain_text("Custom CSV · 20 orders", timeout=15000)
    expect(report).to_have_count(0)
    expect(inbox).to_have_count(0)
    orders.get_by_test_id("reset-demo-dataset-btn").click()
    orders.get_by_test_id("confirm-reset-demo-btn").click()
    for page in (rider, live):
        expect(page.get_by_test_id("dataset-badge")).to_contain_text("60 orders", timeout=20000)
    expect(report).to_be_visible(timeout=20000)
    expect(inbox).to_be_visible(timeout=20000)
    assert len(conflicts) <= 2, f"Repeated stale inbox polling: {len(conflicts)} responses"
    context.close()
    print(f"PASS: three-tab CSV upload and reset, {len(conflicts)} incident conflicts", flush=True)


def verify_incidents(browser, base):
    context = browser.new_context(viewport={"width": 390, "height": 844})
    context.route("https://**", lambda route: route.abort())
    rider = context.new_page()
    errors = []
    rider.on("pageerror", lambda error: errors.append(str(error)))
    rider.goto(base + "/rider")
    rider.get_by_label("Select Rider").select_option("R2")
    report = rider.get_by_text("Report an operational issue")
    report.wait_for()
    live = context.new_page()
    live.on("pageerror", lambda error: errors.append(str(error)))
    live.goto(base + "/live")
    live.get_by_text("Simulated rider incidents").wait_for()
    live.on("dialog", lambda dialog: dialog.accept())
    inbox = live.locator("article").filter(has_text="R2")
    submit = rider.get_by_role("button", name="Submit incident")
    category = rider.get_by_label("Incident category")
    proposal = live.get_by_test_id("pending-proposal-card")

    def reset():
        previous = live.get_by_text("ID: SIM_", exact=False).inner_text()
        live.get_by_role("button", name="Restart simulation").click()
        expect(live.get_by_text(previous, exact=True)).to_have_count(0, timeout=20000)
        expect(live.get_by_text("No matching incidents.")).to_be_visible(timeout=20000)
        # Switching riders can also clear the route update message. Wait for
        # the rider tab to receive the dispatcher's new simulation before reporting.
        current = live.get_by_text("ID: SIM_", exact=False).inner_text().split()[-1]
        rider.wait_for_event("response", predicate=lambda response: (
            response.url.endswith("/api/v1/sim/state") and response.ok
            and response.json()["sim_id"] == current
        ), timeout=20000)
        expect(rider.get_by_text("Simulated route updated", exact=False)).to_have_count(0, timeout=20000)
        expect(report).to_be_visible(timeout=20000)
        if not submit.is_visible():
            report.click()

    def calculate():
        with rider.expect_response(lambda response: response.url.endswith("/api/v1/incidents")
                                   and response.request.method == "POST") as submission:
            submit.click()
        assert submission.value.ok, submission.value.status
        rider.get_by_text("Reported to dispatch", exact=False).wait_for()
        expect(live.get_by_text("1 unresolved · 1 new")).to_be_visible(timeout=15000)
        live.get_by_label("Filter incidents").select_option("New")
        inbox.get_by_text("View details").click()
        expect(inbox).to_contain_text("Simulated rider reported issue")
        live.get_by_label("Filter incidents").select_option("All")
        inbox.get_by_role("button", name="Acknowledge").click()
        expect(inbox).to_contain_text("acknowledged")
        inbox.get_by_role("button", name="Calculate recovery").click()
        expect(proposal).to_be_visible(timeout=30000)
        expect(proposal).to_contain_text("Proposed")
        expect(proposal).to_contain_text("affected")

    report.click()
    category.select_option("failed_delivery")
    submit.click()
    assert rider.locator("form :invalid").count() >= 2
    category.select_option("vehicle_breakdown")
    assert rider.evaluate("document.documentElement.scrollWidth <= innerWidth")
    rider.route("**/api/v1/incidents", lambda route: route.fulfill(
        status=409, json={"detail": "Report blocked for test"}
    ) if route.request.method == "POST" else route.continue_())
    submit.click()
    rider.get_by_text("Report blocked for test").wait_for()
    rider.unroute("**/api/v1/incidents")
    note = rider.locator('input[name="description"]')
    note.fill("contact example@example.com")
    submit.click()
    expect(rider.get_by_text("Remove email addresses and phone numbers", exact=False)).to_be_visible()
    note.fill("Vehicle stopped near gate 3")
    # A dismissed incident may be intentionally filed again with identical data.
    with rider.expect_response(lambda r: r.url.endswith("/api/v1/incidents") and r.request.method == "POST") as first:
        submit.click()
    assert first.value.ok
    first_id = first.value.json()["incident_id"]
    inbox.get_by_role("button", name="Dismiss").click(timeout=15000)
    expect(inbox).to_contain_text("dismissed")
    with rider.expect_response(lambda r: r.url.endswith("/api/v1/incidents") and r.request.method == "POST") as second:
        submit.click()
    assert second.value.ok and second.value.json()["incident_id"] != first_id
    expect(live.get_by_text("1 unresolved · 1 new")).to_be_visible(timeout=15000)
    reset()
    category.select_option("vehicle_breakdown")
    note.fill("Vehicle stopped near gate 3")
    calculate()
    live.get_by_role("button", name="Accept Revised Plan").click()
    expect(inbox).to_contain_text("recovery accepted", timeout=30000)
    expect(rider.get_by_text("Simulated route updated", exact=False)).to_be_visible(timeout=15000)
    expect(rider.get_by_text("Rider offline", exact=True)).to_be_visible(timeout=15000)
    live.reload()
    expect(inbox).to_contain_text("recovery accepted", timeout=20000)
    # A recovery can leave zero or more *incident-specific* exceptions.
    # Other unrelated simulation exceptions must not determine the inbox count.
    with live.expect_response(lambda r: r.url.endswith("/api/v1/incidents") and r.ok) as refreshed:
        live.get_by_label("Filter incidents").select_option("All")
    accepted = next(i for i in refreshed.value.json() if i["status"] == "recovery_accepted")
    assert set(accepted["current_exceptions"]) <= set(accepted["affected"])
    expect(live.get_by_text(f"{int(bool(accepted['current_exceptions']))} unresolved · 0 new")).to_be_visible()
    expect(rider.get_by_text("Read-only during simulated execution", exact=False)).to_be_visible()
    expect(rider.get_by_role("button", name="Mark Delivered", exact=True).first).to_be_disabled()
    print("PASS: mobile form, validation, re-report, breakdown, approval, route update and refresh", flush=True)
    reset()
    category.select_option("customer_unavailable")
    order = rider.get_by_label("Assigned order")
    order.select_option(index=1)
    parcel = order.input_value()
    rider.locator('[name="new_start_ist"]').fill("16:00")
    rider.locator('[name="new_end_ist"]').fill("17:30")
    submit.click()
    inbox.get_by_role("checkbox").check(timeout=15000)
    inbox.get_by_role("button", name="Calculate recovery").click()
    expect(proposal).to_be_visible(timeout=30000)
    proposed = proposal.locator("tr").filter(has_text=parcel).locator("td").last.inner_text()
    destination, eta = proposed.split(" · ")
    assert "16:00" <= eta <= "17:30"
    live.get_by_role("button", name="Accept Revised Plan").click()
    expect(inbox).to_contain_text("recovery accepted", timeout=30000)
    expect(live.get_by_text("0 unresolved · 0 new")).to_be_visible()
    live.get_by_label("Filter incidents").select_option("Awaiting action")
    expect(live.get_by_text("No matching incidents.")).to_be_visible()
    live.get_by_label("Filter incidents").select_option("All")
    updated = rider.locator("ol li").filter(has_text=parcel)
    if destination != "R2":
        expect(updated).to_have_count(0, timeout=15000)
        rider.get_by_label("Select Rider").select_option(destination)
    expect(updated).to_contain_text(eta, timeout=15000)
    rider.get_by_label("Select Rider").select_option("R2")
    print("PASS: verified customer window and updated ETA", flush=True)
    reset()
    category.select_option("vehicle_breakdown")
    calculate()
    live.get_by_role("button", name="Reject Proposal").click()
    expect(inbox).to_contain_text("recovery rejected", timeout=20000)
    expect(inbox).to_contain_text("Recovery required")
    expect(proposal).to_have_count(0)
    other = browser.new_page()
    other.goto(base + "/live")
    expect(other.get_by_text("No matching incidents.")).to_be_visible(timeout=30000)
    other.close()
    reset()
    assert not errors, errors
    context.close()
    print("PASS: rejection, separate browser session and reset", flush=True)
