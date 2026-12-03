// Stored extracted values -> what the review panel reads. Model and confidence are not stored, so none is claimed.
export function extractedToRow(extracted) {
  const { source = 'STP', ...fields } = extracted ?? {}
  const meta = Object.fromEntries(Object.entries(fields).map(([k, v]) =>
    [k, { extracted_value: v, actual_value: v, source, extracted_by: null, extracted_confidence: null }]))
  return { ocr_fields: fields, fields_meta: meta }
}
