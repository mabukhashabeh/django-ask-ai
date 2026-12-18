New `SENSITIVE_FIELD_NAMES` setting hides secret-like columns from the schema
and the validator, matched as whole words: `secret`, `api_key`, `session_key`,
`session_data`, `salt`, `otp`, `totp`, `mfa`, `jwt`, `cvv`, `cvc`, `pin`,
`passport`, `national_id`, `tax_id`, `date_of_birth`, `dob`. This hides, for
example, `django.contrib.sessions.Session.session_data`. Set it to `[]` to
restore the previous behaviour.
