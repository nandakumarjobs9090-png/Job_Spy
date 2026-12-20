// Deploy this in https://script.google.com (New Project -> Paste -> Deploy -> Web App)
// Execute as: Me (your Gmail account)
// Who has access: Anyone (protected by SECRET_TOKEN below)

const SECRET_TOKEN = "CHANGE_THIS_TO_ANY_SECRET_STRING";

function doPost(e) {
  try {
    const data = JSON.parse(e.postData.contents);
    if (data.secret !== SECRET_TOKEN) {
      return ContentService.createTextOutput(JSON.stringify({ ok: false, error: "Unauthorized" }))
        .setMimeType(ContentService.MimeType.JSON);
    }

    const attachments = (data.attachments || []).map((att) => {
      const bytes = Utilities.base64Decode(att.content_base64);
      return Utilities.newBlob(bytes, att.mime_type, att.filename);
    });

    if (data.mode === "draft") {
      GmailApp.createDraft(data.to, data.subject, data.body, { attachments: attachments });
    } else {
      GmailApp.sendEmail(data.to, data.subject, data.body, { attachments: attachments });
    }

    return ContentService.createTextOutput(JSON.stringify({ ok: true, mode: data.mode || "send" }))
      .setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService.createTextOutput(JSON.stringify({ ok: false, error: String(err) }))
      .setMimeType(ContentService.MimeType.JSON);
  }
}
