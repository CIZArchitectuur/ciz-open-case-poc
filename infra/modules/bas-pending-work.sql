SELECT (
    EXISTS (SELECT 1 FROM dossier_analyses WHERE status IN ('QUEUED', 'PROCESSING'))
    OR EXISTS (SELECT 1 FROM bas_submissions WHERE status IN ('QUEUED', 'EXTRACTING', 'ANALYSING'))
    OR EXISTS (
        SELECT 1 FROM bas_submissions AS submission
        WHERE submission.status = 'WAITING_FOR_SOURCES'
          AND NOT EXISTS (
              SELECT 1 FROM jsonb_array_elements_text(submission.document_ids) AS source(document_id)
              WHERE NOT EXISTS (
                  SELECT 1 FROM document_extractions AS extraction
                  WHERE extraction.case_id = submission.case_id
                    AND extraction.document_id = source.document_id::uuid
              )
          )
    )
)::int
