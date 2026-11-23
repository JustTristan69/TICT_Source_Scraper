export default async function run(page, ui) {
  await page.route('**/api/dashboard/stats', async (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ collections: { categories: 2, branches: 3, courses: 4, coursesSections: 5 }, active_sources: 1, total_sources: 2, pending_source_proposals: 1, pending_proposals: 2, new_proposals: 1, updated_proposals: 1, conflicts: 0, total_scraping_runs: 4, last_scraping_execution: null, virustotal: { provider: 'VirusTotal', configured: true, message: 'API key detected; URL reputation scans are enabled.' } }) }));
  await page.waitForSelector('.security-status-panel');
  const result = await page.evaluate(() => ({
    status: document.querySelector('.security-status-indicator')?.textContent,
    provider: document.querySelector('.security-status-panel h3')?.textContent,
    message: document.querySelector('.security-status-panel p')?.textContent,
    panelCount: document.querySelectorAll('.security-status-panel').length,
  }));
  await page.screenshot({ path: 'dashboard-vt-status.png', fullPage: true });
  return result;
}
