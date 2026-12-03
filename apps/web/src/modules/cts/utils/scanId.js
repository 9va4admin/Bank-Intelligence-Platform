// Scan images are stored under the scan id. Instrument ids carry it behind an `INST-` (or older `INS-`) prefix.
export const scanIdFromInstrumentId = (instrumentId) => (instrumentId || '').replace(/^INST?-/, '')
