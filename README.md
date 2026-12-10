# strava_watch

Personal marathon training tracker built around Strava activity data.

## Purpose

Follow marathon training progress in one place: weekly mileage, pace trends, and long-run progression leading up to race day.

## Setup

1. Create a Strava API application at https://www.strava.com/settings/api.
2. Copy the client ID and client secret into a local `.env` file (never commit it):

   ```
   STRAVA_CLIENT_ID=your_client_id
   STRAVA_CLIENT_SECRET=your_client_secret
   ```

3. Install dependencies and run the tracker according to the project's code once it's added.

## Notes

- Keep credentials in `.env` or a password manager, not in the repository.
- This README is a starting draft. Update it as features are added.
