const { test, expect } = require('@playwright/test');
const { shot, expectNoGenericError, registerUI, chooseName, uemail, uname, findInFeed, dtLocal } = require('../helpers');

// A <input type="datetime-local"> value (viewer-local) offset from now by `days`.
// Computed (not hard-coded) so "future" stays future whenever the suite runs.
// POST /projects seeds the project AND its FIRST event, then lands on the detail.
// The projects list IS the home feed (FEED.md F2); #/projects is the legacy path.
async function createProject(page, title, startsLocal) {
  await page.goto('/#/projects');
  await page.getByRole('link', { name: /new service project/i }).click();
  await page.locator('input[name=title]').fill(title);
  await page.locator('input[name=location_text]').fill('Riverside Park');
  await page.locator('input[name=starts_at]').fill(startsLocal);
  await page.getByRole('button', { name: /create project/i }).click();
  await expect(page.getByRole('heading', { name: title })).toBeVisible();
}

// A valid 1×1 PNG (resizeImage draws it onto a canvas, so it must decode).
const PNG_1x1 = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
  'base64',
);

test.describe('RSVP flow', () => {
  test('days early, the RSVP says Going, and the check-in screen says when it opens and checks nobody in', async ({ page }, testInfo) => {
    await registerUI(page, uemail('early'), 'password123', 'Early Volunteer');
    await createProject(page, 'E2E Early Cleanup ' + uname(), dtLocal(4));
    await page.getByRole('button', { name: /^rsvp$/i }).click();
    // Days early there is nothing to check in to: the button says the RSVP took (F5).
    await expect(page.getByRole('button', { name: /going/i })).toBeVisible();
    await expect(page.getByRole('button', { name: /^check in$/i })).toHaveCount(0);

    // The event's own check-in screen, opened anyway, says when check-in opens.
    await page.getByRole('link', { name: /^open event$/i }).click();
    await expect(page).toHaveURL(/#\/events\/\d+$/);
    await page.goto(page.url() + '/checkin');
    await expect(page).toHaveURL(/#\/events\/\d+\/checkin$/);
    await expect(page.getByText(/check-in opens/i)).toBeVisible();
    await expect(page.getByText('Volunteer waiver')).toBeVisible();
    await expect(page.getByRole('button', { name: /i agree/i })).toHaveCount(0);
    await shot(page, testInfo, 'not-open-yet');
    await expectNoGenericError(page);
  });

  test('RSVP → check in → check out → back to check in, plus the event-leader toggle', async ({ page, browser }, testInfo) => {
    await registerUI(page, uemail('rsvp'), 'password123', 'RSVP Organizer');
    await createProject(page, 'E2E RSVP Cleanup ' + uname(), dtLocal(0)); // now: check-in is open, not over

    // The action now lives on the event row in the detail's Events section.
    // Nothing yet → RSVP.
    const rsvp = page.getByRole('button', { name: /^rsvp$/i });
    await expect(rsvp).toBeVisible();
    await shot(page, testInfo, 'rsvp-available');
    await rsvp.click();

    // RSVP'd → "Check in", and the RSVP says it took: ✓ Going (tap it to take it back).
    const checkin = page.getByRole('button', { name: /^check in$/i });
    await expect(checkin).toBeVisible();
    await expect(page.getByRole('button', { name: /going/i })).toBeVisible();
    await shot(page, testInfo, 'rsvpd');
    await expectNoGenericError(page);

    // Check in: no scanner in headless Chrome, so the event's own check-in screen,
    // the waiver and I agree (CHECKIN_PROOF.md §7.1). Then back to the project.
    await checkin.click();
    await expect(page).toHaveURL(/#\/events\/\d+\/checkin$/);
    await expect(page.getByText('Volunteer waiver')).toBeVisible();
    await page.getByRole('button', { name: /i agree/i }).click();
    await expect(page.getByText(/you're checked in/i)).toBeVisible();
    await shot(page, testInfo, 'agreed');
    await page.goBack();
    const checkout = page.getByRole('button', { name: /^check out$/i });
    await expect(checkout).toBeVisible();
    await shot(page, testInfo, 'checked-in');
    await expectNoGenericError(page);

    // Check out while still live → the action is "Check in again" (RSVP persists), and
    // beside it how the check-out went.
    await checkout.click();
    await expect(page.getByRole('button', { name: /^check in again$/i })).toBeVisible();
    await expect(page.locator('.my-outcome').first()).toContainText(/^You checked out .+: \d+m, ＋0 tokens\.$/);
    await shot(page, testInfo, 'back-to-check-in');
    await expectNoGenericError(page);

    // "Who's coming" + the event-leader toggle are now on the EVENT lead hub
    // (per event), reached from the event row's Manage link.
    await page.getByRole('link', { name: /^manage$/i }).click();
    await expect(page).toHaveURL(/#\/events\/\d+\/lead$/);
    await expect(page.getByText(/Who's coming \(1\)/i)).toBeVisible();
    // The organizer's own row says so, with no event-leader switch: it is for a volunteer.
    await expect(page.getByText('Organizer', { exact: true })).toBeVisible();
    await expect(page.locator('.switch')).toHaveCount(0);
    await shot(page, testInfo, 'whos-coming');

    // A volunteer RSVPs on their own phone, and the organizer makes them an event leader:
    // the flag persists a reload.
    const eventId = page.url().match(/#\/events\/(\d+)\/lead$/)[1];
    const volCtx = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const vol = await volCtx.newPage();
    await chooseName(vol, 'RSVP Volunteer');
    expect(await vol.evaluate(async (ev) => (await fetch(`/api/events/${ev}/rsvp`, {
      method: 'POST', headers: { Authorization: 'Bearer ' + localStorage.getItem('ai_token') } })).status, eventId)).toBe(200);
    await volCtx.close();
    await page.reload();
    await expect(page.getByText(/Who's coming \(2\)/i)).toBeVisible();
    await page.locator('.switch').first().click();
    await expect(page.locator('.switch input[type=checkbox]').first()).toBeChecked();
    await shot(page, testInfo, 'leader-on');
    await page.reload();
    await expect(page.locator('.switch input[type=checkbox]').first()).toBeChecked();
    await shot(page, testInfo, 'leader-persists');
    await expectNoGenericError(page);
  });

  test('still checked in after the end: Check out on the feed card and the event page', async ({ page }, testInfo) => {
    await registerUI(page, uemail('stayed'), 'password123', 'Stayed Late');
    const title = 'E2E Stayed Late ' + uname();
    await createProject(page, title, dtLocal(0));
    await page.getByRole('button', { name: /^rsvp$/i }).click();
    await page.getByRole('button', { name: /^check in$/i }).click();
    await page.getByRole('button', { name: /i agree/i }).click();
    await expect(page.getByText(/you're checked in/i)).toBeVisible();
    const eventId = page.url().match(/#\/events\/(\d+)\/checkin/)[1];

    // The organizer moves the event 3 hours back: it is over (2 hours planned), and she never
    // left; short of auto-checkout, at twice its planned time (4 hours).
    await page.evaluate(async (ev) => {
      const r = await fetch(`/api/events/${ev}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + localStorage.getItem('ai_token') },
        body: JSON.stringify({ starts_at: new Date(Date.now() - 3 * 3600e3).toISOString() }),
      });
      if (!r.ok) throw new Error('PATCH ' + r.status);
    }, eventId);

    // Home (Upcoming) keeps her card, and it offers Check out, not "Ended".
    await page.goto('/#/');
    await findInFeed(page, title);
    const card = page.locator('a.card', { hasText: title });
    await expect(card.getByRole('button', { name: /^check out$/i })).toBeVisible();
    await shot(page, testInfo, 'feed-check-out-after-end');

    // So does the event page; checking out there works.
    await page.goto(`/#/events/${eventId}`);
    const out = page.getByRole('button', { name: /^check out$/i });
    await expect(out).toBeVisible();
    await out.click();
    await expect(page.getByRole('button', { name: /^check out$/i })).toHaveCount(0);
    await shot(page, testInfo, 'event-checked-out-after-end');
    await expectNoGenericError(page);
  });

  test('act on an event straight from the feed card', async ({ page }, testInfo) => {
    await registerUI(page, uemail('feed'), 'password123', 'Feed Volunteer');
    const title = 'E2E Feed Action ' + uname(); // unique so the feed card is unambiguous across runs
    await createProject(page, title, dtLocal(0)); // now: check-in is open, not over

    // Back to the projects list (Upcoming).
    await page.goto('/#/projects');
    await expect(page).toHaveURL(/#\/projects$/);

    // Find the card and RSVP straight from the list (its embedded event action).
    await findInFeed(page, title);
    const card = page.locator('a.card', { hasText: title });
    await expect(card).toBeVisible();
    await card.getByRole('button', { name: /^rsvp$/i }).click();

    // The button must act in place: URL is STILL the list (did not open the
    // detail), and the card's button now reads "Check in".
    await expect(page).toHaveURL(/#\/projects$/);
    await expect(card.getByRole('button', { name: /^check in$/i })).toBeVisible();
    await shot(page, testInfo, 'feed-rsvpd');
    await expectNoGenericError(page);

    // Check in from the list: the waiver first (no scanner in headless Chrome),
    // then back on the list the card offers "Check out".
    await card.getByRole('button', { name: /^check in$/i }).click();
    await expect(page).toHaveURL(/#\/events\/\d+\/checkin$/);
    await page.getByRole('button', { name: /i agree/i }).click();
    await expect(page.getByText(/you're checked in/i)).toBeVisible();
    await page.goBack();
    await expect(page).toHaveURL(/#\/projects$/);
    // Back on the list its search is kept, so the card is still the one in view.
    await expect(page.locator('#view input[type=search]')).toHaveValue(title);
    await expect(card.getByRole('button', { name: /^check out$/i })).toBeVisible();
    await shot(page, testInfo, 'feed-checked-in');
    await expectNoGenericError(page);
  });

  test('a leader can add a second event; both appear on the project detail', async ({ page }, testInfo) => {
    await registerUI(page, uemail('addevt'), 'password123', 'Multi Event Organizer');
    const title = 'E2E Multi Event ' + uname();
    await createProject(page, title, dtLocal(7)); // seeds the first event

    // The detail lists exactly one event so far (each event row has a Manage link).
    await expect(page.getByText(/^Events$/)).toBeVisible();
    await expect(page.getByRole('link', { name: /^manage$/i })).toHaveCount(1);
    await shot(page, testInfo, 'one-event');

    // Open the "＋ Add event" form and schedule a second occurrence.
    await page.getByRole('button', { name: /add event/i }).click();
    await page.locator('input[name=location_text]').fill('North Gate');
    await page.locator('input[name=starts_at]').fill(dtLocal(14));
    await page.locator('form.add').getByRole('button', { name: /add event/i }).click();

    // Both events now appear (two Manage links) and the new location is listed.
    await expect(page.getByRole('link', { name: /^manage$/i })).toHaveCount(2);
    await expect(page.getByText(/North Gate/)).toBeVisible();
    await shot(page, testInfo, 'two-events');
    await expectNoGenericError(page);
  });

  test('an ended event offers no action — just an ended chip', async ({ page }, testInfo) => {
    await registerUI(page, uemail('over'), 'password123', 'Past Organizer');
    const title = 'E2E Ended Event ' + uname();
    // The create form warns on past dates, so seed an already-ended event via the API.
    const id = await page.evaluate(async (t) => {
      const token = localStorage.getItem('ai_token');
      const startsAt = new Date(Date.now() - 4 * 3600e3).toISOString();
      const r = await fetch('/api/projects', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
        body: JSON.stringify({ title: t, location_text: 'Old Hall', starts_at: startsAt, expected_minutes: 60 }),
      });
      return (await r.json()).id;
    }, title);

    await page.goto('/#/projects/' + id);
    await expect(page.getByRole('heading', { name: title })).toBeVisible();
    // Over → no button on the event row, just an "Ended" chip.
    await expect(page.getByText(/^Ended$/i)).toBeVisible();
    await expect(page.getByRole('button', { name: /^rsvp$/i })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^check in$/i })).toHaveCount(0);
    await shot(page, testInfo, 'ended');
    await expectNoGenericError(page);
  });

  test('follow a service project', async ({ page }, testInfo) => {
    await registerUI(page, uemail('follow'), 'password123', 'Follow Volunteer');
    const title = 'E2E Follow Project ' + uname(); // unique so the follower count is unambiguous
    await createProject(page, title, dtLocal(7)); // future → live, never "over"

    // Follow controls sit under the head, open to every signed-in viewer.
    // Broad matcher so the same button survives the "Follow" ⇄ "✓ Following" flip.
    const followBtn = page.getByRole('button', { name: /^(follow|✓ following)$/i });
    await expect(followBtn).toHaveText(/^follow$/i);
    await expect(page.getByText(/^0 followers$/i)).toBeVisible();

    // Follow → button flips to "✓ Following" and the count increments in place.
    await followBtn.click();
    await expect(followBtn).toHaveText(/following/i);
    await expect(page.getByText(/^1 follower$/i)).toBeVisible();
    await shot(page, testInfo, 'following');
    await expectNoGenericError(page);

    // Unfollow → back to "Follow" and 0 followers.
    await followBtn.click();
    await expect(followBtn).toHaveText(/^follow$/i);
    await expect(page.getByText(/^0 followers$/i)).toBeVisible();
    await shot(page, testInfo, 'unfollowed');
    await expectNoGenericError(page);
  });

  test('an ended event lands under Past, not Upcoming', async ({ page }, testInfo) => {
    await registerUI(page, uemail('pasttab'), 'password123', 'Past Tabs Organizer');
    const title = 'E2E Ended Tab ' + uname(); // unique so tab membership is unambiguous
    // Backdated via the API (the create form refuses past dates).
    await page.evaluate(async (t) => {
      const token = localStorage.getItem('ai_token');
      const startsAt = new Date(Date.now() - 4 * 3600e3).toISOString();
      await fetch('/api/projects', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
        body: JSON.stringify({ title: t, location_text: 'Old Hall', starts_at: startsAt, expected_minutes: 60 }),
      });
    }, title);

    await page.goto('/#/projects');
    await expect(page).toHaveURL(/#\/projects$/);
    await findInFeed(page, title);
    // Upcoming (default) must NOT list an ended event.
    await expect(page.locator('a.card', { hasText: title })).toHaveCount(0);
    await shot(page, testInfo, 'upcoming-excludes-ended');

    // Past tab lists it.
    await page.getByRole('button', { name: /^past$/i }).click();
    await findInFeed(page, title);
    await expect(page.locator('a.card', { hasText: title })).toBeVisible();
    await shot(page, testInfo, 'past-includes-ended');
    await expectNoGenericError(page);
  });

  test('project images: first upload becomes the cover, and the cover can be switched', async ({ page }, testInfo) => {
    await registerUI(page, uemail('img'), 'password123', 'Photo Organizer');
    await createProject(page, 'E2E Photo Project ' + uname(), dtLocal(7));

    const fileInput = page.locator('input[type=file]');

    // First photo → auto-primary → a cover renders with a ★ badge.
    await fileInput.setInputFiles({ name: 'before.png', mimeType: 'image/png', buffer: PNG_1x1 });
    await expect(page.locator('img.cover')).toBeVisible();
    await expect(page.locator('.primary-badge')).toHaveCount(1);
    await shot(page, testInfo, 'first-image-cover');
    await expectNoGenericError(page);

    // Second photo → two thumbs, still exactly one cover.
    await page.locator('input[type=file]').setInputFiles({ name: 'after.png', mimeType: 'image/png', buffer: PNG_1x1 });
    await expect(page.locator('.thumb')).toHaveCount(2);

    // Switch the cover to the other photo (the ☆ on the non-primary thumb).
    await page.locator('.thumb-star').first().click();
    await expect(page.locator('img.cover')).toBeVisible();
    await expect(page.locator('.primary-badge')).toHaveCount(1);
    await shot(page, testInfo, 'switched-cover');
    await expectNoGenericError(page);
  });

  test('event images: a leader uploads a photo from the lead hub; it becomes the event cover', async ({ page }, testInfo) => {
    await registerUI(page, uemail('evimg'), 'password123', 'Event Photo Lead');
    const title = 'E2E Event Photo ' + uname();
    await createProject(page, title, dtLocal(7)); // seeds the first event

    // Into the event lead hub via the event row's Manage link.
    await page.getByRole('link', { name: /^manage$/i }).click();
    await expect(page).toHaveURL(/#\/events\/(\d+)\/lead$/);
    const eventId = page.url().match(/events\/(\d+)\/lead/)[1];

    // Upload a photo from the lead hub's Photos section.
    await expect(page.getByText(/^Photos$/)).toBeVisible();
    await page.locator('input[type=file]').setInputFiles({ name: 'event.png', mimeType: 'image/png', buffer: PNG_1x1 });

    // First photo auto-becomes the event cover → a ★ primary badge on the thumb.
    await expect(page.locator('.primary-badge')).toHaveCount(1);
    await shot(page, testInfo, 'event-photo-cover');
    await expectNoGenericError(page);

    // On the event detail, that event cover renders full-width.
    await page.goto(`/#/events/${eventId}`);
    await expect(page.locator('img.cover')).toBeVisible();
    await shot(page, testInfo, 'event-detail-cover');
    await expectNoGenericError(page);
  });
});
