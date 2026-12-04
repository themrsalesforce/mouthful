# Using Mouthful

## Set up your journal

Open the journal and choose **Create an account**. Choose a username and password to open your own journal. On your next visit, choose **Sign in** and use the same credentials. If your operator manages registration, use the credentials they provided. On iPhone, open the link in Safari, tap Share, then Add to Home Screen. If Safari offers “Open as Web App,” leave it enabled.

In **Settings → Daily targets**, enter your calorie goal, estimated daily burn, and protein, carb and fat targets. Choose the date they start. The journal uses the targets in effect on each day. Under **Preferences**, check the timezone that should decide when your day starts. Dietary notes are optional.

## Log a meal in chat

After the operator connects your assistant, send it a meal photo. For a menu, tell it which items you ate. Confirm the portion or ingredients when it asks. The assistant can hold an uncertain entry as pending. Your totals change once the meal is confirmed.

Open **Today** to see what you ate, what remains against your goal and your estimated deficit against burn. Tap a photo to enlarge it. Tap a meal to review its source, confidence and notes. Use **Add meal** to log manually, or take a photo from Today. When the server has a Grok or OpenAI key, that photo comes back with an estimate you can edit before saving. Use **Edit meal** to correct an entry. Open **History** or tap the day title to revisit a date.

## Connect or disconnect the assistant

Open **Settings → Connect your AI agent → Message your agent**. Send the prepared message in your private chat. Your agent opens the journal in its own browser and sends you a one-time link. Open the link within 10 minutes, sign in or create your journal, and tap **Connect agent**. Ask your agent to log a meal. Its browser can read journal days and add meals for 90 days. Use **Disconnect agent** in Settings to end access earlier.

For an API-only connector, create an API key under **Manual API key** and save it immediately in the connector's private secret field or your password manager. A replacement key takes effect as soon as you rotate it. Update the connector with that value, or choose **Revoke API key** to disconnect it. The operator can find the endpoint contract and test day in the [integration guide](INTEGRATION.md).

## Export or erase data

**Settings → Export data and photos** downloads a private ZIP with journal JSON and photos. Store it somewhere private. **Delete account and data** requires your password and removes the account from the active journal. The production operator should confirm the configured expiry of encrypted backups before launch.
