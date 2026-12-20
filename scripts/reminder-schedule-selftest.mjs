#!/usr/bin/env node
// Reminder schedule self-test: computeUpcomingReminders in js/reminders.js.
//
// Daily reminders used to be spaced by fixed 24-hour blocks, so an 8:00
// reminder fired at 9:00 after a daylight saving change. Shot reminders only
// looked 8 cadences past the last shot, so a user months overdue got none.
//
//   run via: bash scripts/run-tests.sh
import { loadApp, Assert } from './lib/app-harness.mjs';

// Device clock in UTC, user's setting in New York: reminders must follow the setting.
process.env.TZ = 'UTC';

const A = new Assert('reminder-schedule');
const { R } = await loadApp({ domMode: 'stub' });

// Pin "now" to 2027-03-05 12:00 UTC: the 30-day horizon crosses the US
// spring-forward change on 2027-03-14.
const NOW = Date.UTC(2027, 2, 5, 12, 0);
R(`
  const RealDate = Date;
  globalThis.Date = class extends RealDate {
    constructor(...a) { if (a.length) super(...a); else super(${NOW}); }
    static now() { return ${NOW}; }
  };
  settings.timezone = 'America/New_York';
  getUserTz = () => 'America/New_York';
  globalThis.__shots = [];
  getShotsSorted = async () => __shots;
`);

// ---------- 1. daily reminder keeps 08:00 local across the change ----------
R('settings.notify = false;');
const key = R('DAILY_REMINDERS[0].key');
R(`settings.dailyReminders = { [${JSON.stringify(key)}]: { enabled: true, time: '08:00' } };`);
const daily = await R('computeUpcomingReminders(false)');
const hours = daily.map(r => new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
}).format(new Date(r.fireAt * 1000)));
A.eq('14 daily reminders', daily.length, 14);
A.check('every daily reminder at 08:00 New York time: ' + [...new Set(hours)].join(','), hours.every(h => h === '08:00'));

// ---------- 2. a shot 10 weeks overdue still gets future reminders ----------
R(`settings.dailyReminders = {}; settings.notify = true; settings.cadenceDays = 7; settings.notifyLeadMinutes = 0;
   __shots = [{ when: new Date(${NOW} - 70 * 86400000).toISOString() }];`);
const shots = await R('computeUpcomingReminders(true)');
A.check('overdue shot gets reminders (' + shots.length + ')', shots.length >= 4);
A.check('all shot reminders are in the future', shots.every(r => r.fireAt * 1000 > NOW));

// ---------- 3. shot reminders keep the shot's local time across the change ----------
// Last shot 2027-03-03 09:00 New York (before the change), daily cadence.
R(`settings.cadenceDays = 1; __shots = [{ when: '2027-03-03T14:00:00.000Z' }];`);
const daily2 = await R('computeUpcomingReminders(true)');
R(`settings.cadenceDays = 7;`);
const weekly = await R('computeUpcomingReminders(true)');
const nyHour = (r) => new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
}).format(new Date(r.fireAt * 1000));
const wh = weekly.map(nyHour);
A.check('weekly shot reminders at 09:00 New York time: ' + [...new Set(wh)].join(','), wh.length >= 4 && wh.every(h => h === '09:00'));
A.check('daily shot reminders all in the future: ' + daily2.length, daily2.length === 8 && daily2[0].fireAt * 1000 > NOW);

// ---------- 4. a daily shot overdue by years still gets future reminders ----------
R(`settings.cadenceDays = 1; __shots = [{ when: new Date(${NOW} - 3000 * 86400000).toISOString() }];`);
const old = await R('computeUpcomingReminders(true)');
A.check('3000-day-overdue daily shot gets reminders (' + old.length + ')', old.length === 8 && old.every(r => r.fireAt * 1000 > NOW));

// ---------- 5. countdown and local reminder use the same due date ----------
// 09:00 New York on 2027-03-10, weekly: due 09:00 New York on 2027-03-17, after
// the change. The device is on UTC, so device-time arithmetic would say 10:00.
R(`settings.cadenceDays = 7;`);
A.eq('next due date keeps 09:00 New York', R(`nextShotDate('2027-03-10T14:00:00.000Z').toISOString()`), '2027-03-17T13:00:00.000Z');
R(`__shots = [{ when: '2027-03-10T14:00:00.000Z' }];`);
const first = (await R('computeUpcomingReminders(true)'))[0];
A.eq('cloud reminder matches the countdown', first && first.fireAt * 1000, Date.parse('2027-03-17T13:00:00.000Z'));
// A broken timezone setting falls back to device time instead of throwing.
R(`getUserTz = () => 'Not/AZone';`);
A.eq('bad timezone falls back to device time', R(`nextShotDate('2027-03-10T14:00:00.000Z').toISOString()`), '2027-03-17T14:00:00.000Z');
R(`getUserTz = () => 'America/New_York';`);

// ---------- 6. calendar export repeats at local wall time ----------
const ics = R(`buildICS('2027-03-10T14:00:00.000Z')`);
A.check('calendar event starts 09:00 New York local', ics.includes('DTSTART;TZID=America/New_York:20270317T090000'), ics.split('\r\n').find(l => l.startsWith('DTSTART')));
A.check('calendar export has no UTC start', !/DTSTART:\d{8}T\d{6}Z/.test(ics));
A.check('calendar export defines its timezone', ics.includes('BEGIN:VTIMEZONE\r\nTZID:America/New_York'));
A.check('New York daylight onset, 2nd Sunday of March 2027, 02:00', ics.includes('BEGIN:DAYLIGHT\r\nDTSTART:20270314T020000\r\nTZOFFSETFROM:-0500\r\nTZOFFSETTO:-0400\r\nEND:DAYLIGHT'));
A.check('New York standard onset, 1st Sunday of November 2027, 02:00', ics.includes('BEGIN:STANDARD\r\nDTSTART:20271107T020000\r\nTZOFFSETFROM:-0400\r\nTZOFFSETTO:-0500\r\nEND:STANDARD'));
A.check('later years listed too (2036)', ics.includes('DTSTART:20360309T020000'));
A.check('no guessed yearly rule', !ics.includes('FREQ=YEARLY'));
// A 02:30 shot whose next week lands in the spring-forward gap keeps 02:30.
const gap = R(`buildICS('2027-03-07T07:30:00.000Z')`);
A.check('shot due in the DST gap keeps its wall time', gap.includes('DTSTART;TZID=America/New_York:20270314T023000'), gap.split('\r\n').find(l => l.startsWith('DTSTART;')));
// RFC 5545 reads a gap time with the offset before the gap: 02:30 EST, so 03:30 EDT.
// The app's countdown and reminders must land on that same instant.
A.eq('app resolves the gap time like calendars do', R(`nextShotDate('2027-03-07T07:30:00.000Z').toISOString()`), '2027-03-14T07:30:00.000Z');
A.eq('Berlin gap 02:30 becomes 03:30 CEST', R(`zonedWallToUtc('Europe/Berlin', '2027-03-28', 2, 30).toISOString()`), '2027-03-28T01:30:00.000Z');
A.eq('New York repeated 01:30 takes the first one', R(`zonedWallToUtc('America/New_York', '2027-11-07', 1, 30).toISOString()`), '2027-11-07T05:30:00.000Z');
A.eq('ordinary time unchanged', R(`zonedWallToUtc('Asia/Kolkata', '2027-06-01', 9, 15).toISOString()`), '2027-06-01T03:45:00.000Z');
R(`getUserTz = () => 'Europe/Berlin';`);
A.check('Berlin daylight onset, last Sunday of March', R(`buildICS('2027-03-10T14:00:00.000Z')`).includes('DTSTART:20270328T020000\r\nTZOFFSETFROM:+0100\r\nTZOFFSETTO:+0200'));
// Jerusalem moves on the Friday before the last Sunday: no nth-weekday rule fits every year.
R(`getUserTz = () => 'Asia/Jerusalem';`);
A.check('Jerusalem 2028 onset is Friday March 24', R(`buildICS('2026-12-10T08:00:00.000Z')`).includes('DTSTART:20280324T020000\r\nTZOFFSETFROM:+0200\r\nTZOFFSETTO:+0300'));
R(`getUserTz = () => 'Australia/Sydney';`);
A.check('Sydney starts the year on daylight time', R(`buildICS('2027-03-10T14:00:00.000Z')`).includes('BEGIN:DAYLIGHT\r\nDTSTART:20270101T000000\r\nTZOFFSETFROM:+1100'));
R(`getUserTz = () => 'Asia/Tokyo';`);
const tokyo = R(`buildICS('2027-03-10T14:00:00.000Z')`);
A.check('zone without DST gets one fixed offset', tokyo.includes('BEGIN:STANDARD\r\nDTSTART:20270101T000000\r\nTZOFFSETFROM:+0900\r\nTZOFFSETTO:+0900\r\nEND:STANDARD\r\nEND:VTIMEZONE'));
R(`getUserTz = () => 'Not/AZone';`);
const bad = R(`buildICS('2027-03-10T14:00:00.000Z')`);
A.check('bad timezone: UTC start, no VTIMEZONE', /DTSTART:\d{8}T\d{6}Z/.test(bad) && !bad.includes('VTIMEZONE'));
R(`getUserTz = () => 'America/New_York';`);

A.report();
