INSERT INTO ibs (ib_name, ib_code)
VALUES ('한국투자증권', 'KIS')
ON CONFLICT (ib_code)
DO UPDATE SET ib_name = EXCLUDED.ib_name;