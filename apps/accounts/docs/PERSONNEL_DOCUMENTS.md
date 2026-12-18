# Personnel documents

Passport, NYSC, proof of address, and next of kin are files on the person. School certificates are qualification rows, and other certificates are certification rows. Each row can hold one optional file. This is separate from annual leave confirmation and from leave-request attachments. Leave files stay on the leave request.

The profile and employee screens that show these lists are updated separately. This note is the API they call.

---

## Access

| Who | Own rows and files | Another person's rows and files |
| --- | --- | --- |
| The employee | Create, edit, upload, list, open, download, delete | No access |
| HR | Create, edit, upload, list, open, download, delete | Create, edit, upload, list, open, download, delete |
| Executive Director | Same as any employee, for their own records | List, open, download |
| Managing Director | Same as any employee, for their own records | List, open, download |
| Everyone else | Their own records only | 403 |

Line managers, supervisors, and team leads do not see another employee's documents or rows. They can still manage their own. The passport image is the exception: any signed-in user can load `GET /api/v1/users/{user_id}/passport/` so it can be shown as a profile photo. They still cannot list, upload, or delete that file through the documents API.

`UserPersonnelDetailView` still uses `IsOwnerOrHR`. That allows the owner, HR, or Django `is_staff`. It does not allow `EXECUTIVE_DIRECTOR` or `MANAGING_DIRECTOR`. Document reads use `CanAccessPersonnelRecords`, so directors can open files without gaining write access to confirmation or the rest of the personnel form.

---

## Passport, NYSC, proof of address, and next of kin

`PersonnelDocument` is one file.

- `employee` — the person the file is about. Deleting that user deletes the rows, and the stored objects go with them.
- `category` — `PASSPORT`, `NYSC`, `PROOF_OF_ADDRESS`, or `NEXT_OF_KIN`.
- `file` — private storage, same pattern as `LeaveAttachmentStorage`, under `personnel-documents/`. The object name is a UUID. The original filename is not the object name.
- `original_filename`, `content_type`, `size`
- `uploaded_by` — who sent the file. This can be the employee or HR. The link is not stored.

How a new upload behaves:

- `PASSPORT` — one image (JPEG, PNG, or WebP). A new upload replaces the photo and deletes the stored object. PDF is rejected.
- `NYSC` — adds a file, up to 10.
- `PROOF_OF_ADDRESS` — one file. A new upload replaces it and deletes the stored object.
- `NEXT_OF_KIN` — adds a file until there are two.

Limits:

- PDF, JPEG, PNG, and WebP, except the passport, which is an image only. The declared type must match the file header.
- 5 MB per file.

`GET` accepts an optional `?category=`. The four categories are accepted in any case. Any other category, including `BIODATA`, `OTHER`, and `CREDENTIALS`, is rejected.

`GET /api/v1/users/{user_id}/passport/` streams the current passport image for any signed-in user. It returns 404 when there is no photo. The response is `Cache-Control: private, no-store`.

---

## Qualifications and certifications

School certificates and statements of result are qualification rows. Other certificates and certifications are certification rows. The old `User` columns (`qualification_*` and `certification_*`) stay in the database so a rollback still has the text. `GET /api/v1/users/{user_id}/personnel/` still returns those columns. `PATCH` and `PUT` on that endpoint ignore them. New saves go to the row APIs below.

A qualification row:

- `school` — required on create and on every later save. A migrated row with a blank school can be read, and the next save is rejected until school is set.
- `course`, `degree`, `grade` — optional text.
- `start_date`, `end_date` — optional dates.
- one optional file.

A certification row:

- `institution` — required on create and on every later save, same rule as school.
- `course`, `issuing_body`, `license_number` — optional text.
- `start_date`, `end_date` — optional dates.
- one optional file.

Issuing body and license number live on the certification row, not on the file.

Uploading a file onto a row that already has one replaces that file and deletes the previous stored object. `DELETE` of the file leaves the row. `DELETE` of the row deletes the file.

Cap is 10 qualification rows and 10 certification rows per user.

Profile completeness still counts qualification school and degree. A value on the legacy column or on any qualification row counts. Saving a qualification row refreshes the stored score. Certification rows are not part of that checklist.

---

## Files

Storage follows `apps/leave/storage.py` with location `personnel-documents/`.

- S3 when `AWS_STORAGE_BUCKET_NAME` is set: private object, no public ACL.
- Local disk otherwise: `media/personnel-documents/`. `storage.url()` is disabled.
- The link action returns `{"url", "expires_in": 300}` on S3, or streams the file locally.
- Body is `{"disposition": "inline"}` or `{"disposition": "attachment"}`.
- Do not store or email the URL. It is minted when someone opens or downloads.

Allowed types and the 5 MB cap match leave attachments.

---

## API

All paths are under `/api/v1/`. Lists are JSON arrays, not paginated pages. Responses never include a stored file URL or the storage object name.

### Qualifications

- `GET /api/v1/users/{user_id}/qualifications/`
- `POST /api/v1/users/{user_id}/qualifications/` — JSON body with the text and dates.
- `PATCH /api/v1/users/{user_id}/qualifications/{id}/`
- `DELETE /api/v1/users/{user_id}/qualifications/{id}/`
- `POST /api/v1/users/{user_id}/qualifications/{id}/file/` — multipart field name `file`. 201 when the row had no file, 200 when it replaces one.
- `DELETE /api/v1/users/{user_id}/qualifications/{id}/file/` — 204, row remains. 404 when the row has no file.
- `POST /api/v1/users/{user_id}/qualifications/{id}/file/link/`

A qualification response:

```json
{
  "id": "uuid",
  "school": "UNILAG",
  "course": "Law",
  "degree": "LL.B",
  "grade": "Second Class",
  "start_date": "2012-09-01",
  "end_date": "2016-07-01",
  "file": {
    "original_filename": "degree.pdf",
    "content_type": "application/pdf",
    "size": 1200,
    "uploaded_by": {"id": "uuid", "email": "ada@example.com", "first_name": "Ada", "last_name": "Lovelace"}
  },
  "created_at": "2026-12-14T09:00:00Z",
  "updated_at": "2026-12-14T09:00:00Z"
}
```

`file` is `null` when the row has no file. `uploaded_by` inside `file` can be `null` if that account was removed later.

### Certifications

The same five routes under `/api/v1/users/{user_id}/certifications/`. The text fields are `institution`, `course`, `issuing_body`, `license_number`, `start_date`, and `end_date`. The file object has the same shape.

### Passport, NYSC, proof of address, and next of kin

- `GET /api/v1/users/{user_id}/passport/` — the profile photo. Any signed-in user.
- `GET /api/v1/users/{user_id}/documents/`
- `POST /api/v1/users/{user_id}/documents/` — multipart `file` and `category`.
- `DELETE /api/v1/users/{user_id}/documents/{id}/` — deletes the row and the stored object.
- `POST /api/v1/users/{user_id}/documents/{id}/link/`

A document response:

```json
{
  "id": "uuid",
  "category": "NYSC",
  "original_filename": "nysc.pdf",
  "content_type": "application/pdf",
  "size": 1200,
  "uploaded_by": {"id": "uuid", "email": "ada@example.com", "first_name": "Ada", "last_name": "Lovelace"},
  "created_at": "2026-12-14T09:00:00Z"
}
```

There is no `PATCH` on a document. Passport and proof of address are replaced by uploading again. NYSC and next of kin are removed with `DELETE`, then uploaded again.

---

## Migration

For each user who has any `qualification_school`, `qualification_course`, `qualification_degree`, `qualification_grade`, `qualification_start_date`, or `qualification_end_date`, one qualification row is created and those values are copied. The file is left empty. The row is kept even when school is blank.

The same copy runs for `certification_institution`, `certification_course`, `certification_issuing_body`, `certification_license_number`, `certification_start_date`, and `certification_end_date` into one certification row, even when institution is blank.

Blank text does not count. A date on its own does. The next save of a blank-school or blank-institution row is rejected until that field is filled.

---

## Out of scope

- Leave-request attachments.
- Letting a line manager, supervisor, or team lead browse someone else's documents.
- Giving the Executive Director or Managing Director write access to the personnel form, including `confirmation_status`.
- Word, Excel, or zip uploads.
- Deleting the legacy qualification and certification columns on `User`.
