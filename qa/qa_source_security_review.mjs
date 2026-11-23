export default async function run(page, ui) {
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    let data = [];
    const acceptScan = { status: 'completed', verdict: 'accept', score: 0, reasons: ['No suspicious patterns found.'], scope: 'Metadata preflight only.', scanned_at: '2026-11-20T10:00:00Z' };
    if (path.endsWith('/source-proposals')) {
      data = [
        { id: 'safe-request', status: 'pending', detected_at: '2026-11-20T10:00:00Z', payload: { name: 'Public handbook', url: 'https://example.com/handbook.pdf' }, security_scan: acceptScan },
        { id: 'flag-request', status: 'pending', detected_at: '2026-11-20T10:05:00Z', payload: { name: 'Suspicious source', url: 'https://example.com/bad' }, security_scan: { ...acceptScan, verdict: 'flag', score: 60, reasons: ['Suspicious script and malware indicators.'] } },
      ];
    }
    if (path.endsWith('/api/proposals')) {
      data = [{ id: 'content-request', status: 'pending', target_collection: 'courses', target_id: null, change_type: 'new', detected_at: '2026-11-20T10:10:00Z', payload: { course_id: 'sample', title: 'Sample scraped content', summary: 'PDF content' }, source_name: 'Public handbook', source_url: 'https://example.com/handbook.pdf', security_scan: acceptScan }];
    }
    if (path.endsWith('/api/proposals/content-request')) {
      data = { id: 'content-request', status: 'pending', target_collection: 'courses', target_id: null, change_type: 'new', detected_at: '2026-11-20T10:10:00Z', payload: { course_id: 'sample', title: 'Sample scraped content', summary: 'PDF content' }, source_name: 'Public handbook', source_url: 'https://example.com/handbook.pdf', security_scan: acceptScan };
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(data) });
  });
  const before = await ui.snapshot();
  const review = before.match(/@(e\d+) button "Review Center"/)?.[1];
  if (!review) return { error: 'Review Center navigation missing', before };
  await ui.click(review);
  await page.waitForSelector('.security-scan-result');
  await page.waitForFunction(() => document.querySelectorAll('.security-scan-result').length >= 3);
  const result = await page.evaluate(() => ({
    outcomes: [...document.querySelectorAll('.security-scan-result strong')].map((e) => e.textContent),
    approveButtons: [...document.querySelectorAll('[data-source-proposal-action="approve"]')].map((e) => ({ disabled: e.disabled, title: e.title })),
  }));
  await page.screenshot({ path: 'source-security-review.png', fullPage: true });
  return result;
}
