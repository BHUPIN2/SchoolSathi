# School Saathi

School Saathi gives families a Nepali and English parent portal. The school office records each student's fees, payments and results, and publishes notices for all families. The optional WhatsApp connection answers a fee question sent by a registered guardian.

## Start the school edition

On Windows, extract the ZIP, install Python 3.10 or newer and double-click **Start School.cmd**. On first use, choose a school office password. The office opens in your browser. Keep the school window running while using the system. For manual setup or another operating system, follow these steps.

1. Install Python 3.10 or newer on the school's computer. Unzip this whole folder to a location the school controls.
2. In a terminal opened inside this folder, run `python server.py --set-office-password`. Enter a private school office password of at least 12 characters when prompted.
3. Run `python server.py` and leave the terminal running while using the portal.
4. Open [the school office](http://127.0.0.1:8000/staff/) on that computer. Sign in with the office password and add a student, fee and payment. Publish a result and a notice to try those features.
5. Open [the parent portal](http://127.0.0.1:8000/). Use the student's school-issued ID and PIN to check their records. Give the PIN privately to the guardian. The standalone school database starts empty.

If Windows uses the Python launcher, replace `python` with `py`. The school service uses Python's standard library. You can also supply the office password with the `SCHOOL_STAFF_PASSWORD` environment variable. When set, that value takes precedence over the password saved during setup.

## Keep records

The service calculates balances from individual fee charges and dated payments. Staff can enter partial payments. Retrying a payment with the same reference records it once. Notices appear for everyone using the parent portal, so put individual student information in that student's private results or fee record.

Data is saved in `data/school.sqlite3`. Keep this folder private to authorized school staff. For a consistent backup, stop the service and copy the entire `data` folder to protected storage. Restore that folder beside `server.py` while the service is stopped, then restart it. You can choose a different persistent database path with `SCHOOL_DB` and a displayed school name with `SCHOOL_NAME`.

Run `python server.py --student-access STUDENT_ID` on the server to change a student's PIN, replace a guardian number after verifying it, or remove an old number. Each student record supports one verified WhatsApp number. Siblings can share a guardian's number. To revoke staff sessions and change the saved office password, run `python server.py --set-office-password`.

## Let parents connect from their phones

The default address opens on the school computer. To serve families across the internet, run the service on a school-controlled host with persistent disk and a public HTTPS domain. Put an HTTPS reverse proxy in front of the loopback service, preserve the public Host header, and set `SCHOOL_ORIGIN` to the exact external HTTPS origin, such as `https://parents.example.edu.np`, before starting Python. Only the proxy should be reachable on the public network. Set up a process supervisor and database backups on that host.

## Connect a school WhatsApp number

The normal flow is one tap on WhatsApp in the portal followed by **Send** in the chat. The school receives the question through the WhatsApp Business Platform and the server replies in Nepali and English. Verified guardians can send **शुल्क** or **FEE** at any time. A guardian with multiple students gets one fee summary per child. An unregistered sender receives instructions to contact the office.

1. In Meta's developer dashboard, set up the WhatsApp Business Platform for the school, register a sending number, and arrange server-side access to the WhatsApp Business Account. Use an access token with the appropriate WhatsApp messaging permission. Use Meta's test number and an allowed test recipient for initial integration testing.
2. In the school's hosting environment, set the values listed below and restart the service. Keep secrets on the server. For a local trial, supply them through the terminal environment. The Python service reads environment variables at startup.
3. In the Meta app's WhatsApp webhook configuration, set the callback URL to `https://YOUR-SCHOOL-DOMAIN/webhooks/whatsapp`. Enter the same verification token as `WA_VERIFY_TOKEN`. Subscribe the app and WhatsApp Business Account to the **messages** webhook field. The callback needs to be directly reachable by Meta over HTTPS.
4. In the school office, confirm that a test guardian controls their number and add it with the country code (for example, start a Nepal number with 977). Open the portal, tap WhatsApp and send the suggested fee question from that registered number. Compare the returned balance against the school's fee and payment entries before sharing the link more widely.

| Environment variable | Value |
| --- | --- |
| `WA_PHONE_NUMBER` | The school's WhatsApp number with country code, used for the chat link |
| `WA_PHONE_NUMBER_ID` | Meta's phone number ID for that same sending number |
| `WA_ACCESS_TOKEN` | The server access token for the school WhatsApp account |
| `WA_APP_SECRET` | The Meta app secret, used to verify webhook signatures |
| `WA_VERIFY_TOKEN` | A long random value chosen by the school for the webhook subscription challenge |
| `WA_GRAPH_VERSION` | The supported Graph API version selected for the school app, including the leading v |

The parent portal offers the live WhatsApp link when all six values are configured. A correct link alone cannot verify Meta approval, webhook subscription or delivery. Incoming signatures and the receiving school number ID are checked before a reply is generated. The server uses the sender's WhatsApp number to select records and accepts no student ID or phone number typed into the chat as evidence of guardianship. It sends replies to incoming messages, with no scheduled or bulk reminders.

[Meta WhatsApp Business Platform documentation](https://developers.facebook.com/documentation/business-messaging/whatsapp/about-the-platform/) · [WhatsApp click-to-chat guide](https://faq.whatsapp.com/5913398998672934/?locale=en_US)
