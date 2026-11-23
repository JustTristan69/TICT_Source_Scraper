export default async function run(page, ui) {
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    let data = [];
    if (url.pathname.endsWith('/api/knowledge')) {
      data = [{ id: 'qa-course-1', target_collection: 'courses', course_id: 'qa-course', title: 'Sample editable course', category_id: 'privacy', branch_id: 'governance', summary: 'A long-form sample summary to edit.', content_hash: 'hash-1' }];
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(data) });
  });
  const before = await ui.snapshot();
  const nav = before.match(/@(e\d+) button "Knowledge Database"/)?.[1];
  if (!nav) return { error: 'Knowledge Database navigation is missing', before };
  await ui.click(nav);
  await page.waitForSelector('#knowledge-results');
  await page.waitForSelector('[data-knowledge-edit]');
  const editButton = page.locator('[data-knowledge-edit]').first();
  await editButton.click();
  await page.waitForSelector('#knowledge-edit-form');
  const result = await page.evaluate(() => ({
    editorHeading: document.querySelector('.editor-title h3')?.textContent,
    fields: [...document.querySelectorAll('#knowledge-edit-form input, #knowledge-edit-form textarea')].map((field) => ({ name: field.name, value: field.value })),
    readOnlyDetails: !!document.querySelector('.editor-metadata'),
  }));
  await page.screenshot({ path: 'knowledge-editor.png', fullPage: true });
  return result;
}
