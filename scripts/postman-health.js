// Derived from OpenAPI Health and Envelope; no credentials and no external reporting.
pm.test('HTTP success', () => pm.response.to.have.status(200));
const result = pm.response.json();
pm.test('Envelope OK', () => pm.expect(result.code).to.equal('OK'));
pm.test('API available', () => pm.expect(result.data.api).to.equal(true));
pm.test('MySQL available', () => pm.expect(result.data.database).to.equal(true));
pm.test('Worker heartbeat available', () => pm.expect(result.data.worker).to.equal(true));
