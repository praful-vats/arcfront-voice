# AWS deployment (pilot)

Target: ECS Fargate behind an HTTPS load balancer, RDS PostgreSQL, and Secrets Manager for keys.
Gemini runs in a Google Cloud project covered by a Google BAA. The service reaches it through
Workload Identity Federation, so no long-lived Google keys are stored.

> Status: these files are written but **not yet run against AWS**. Docker was not available in
> the build environment. Run the steps in a sandbox account first. `task-definition.json` has
> placeholders (`ACCOUNT_ID`, `REGION`, `YOUR-DOMAIN`, `YOUR_GCP_PROJECT`) that you must fill in.

## 0. Compliance prerequisites (before any real patient data)
1. **AWS BAA:** in the console, open AWS Artifact, go to Agreements, and accept the AWS Business
   Associate Addendum on the account that will hold PHI.
2. **Google BAA:** accept the Google Cloud BAA for the organization, then enable Vertex AI in a
   project under it. Confirm that Gemini on Vertex is in scope for your contract.
3. **Twilio and ElevenLabs:** confirm each has a BAA available for your plan. Do not assume.
4. Use only the Standard Mode Vertex path (project + IAM) for PHI. The Express key path
   (`GEMINI_API_KEY`) is for development only.

## 1. Network and database
- VPC with two private subnets for the app, two private subnets for the database, and two public
  subnets for the ALB.
- RDS PostgreSQL, encrypted with KMS, Multi-AZ, no public access, in the database subnets. The
  security group allows port 5432 only from the app's security group.
- Database URL format for the secret: `postgresql+psycopg://USER:PASS@HOST:5432/arcfront`

## 2. Secrets (Secrets Manager, one secret per value)
```
aws secretsmanager create-secret --name arcfront/database-url        --secret-string 'postgresql+psycopg://...'
aws secretsmanager create-secret --name arcfront/encryption-key      --secret-string "<output of Fernet.generate_key()>"
aws secretsmanager create-secret --name arcfront/phone-hash-secret   --secret-string "<random 32+ bytes>"
aws secretsmanager create-secret --name arcfront/admin-token         --secret-string "<random 32+ bytes>"
aws secretsmanager create-secret --name arcfront/stream-secret       --secret-string "<random 32+ bytes>"
aws secretsmanager create-secret --name arcfront/twilio-account-sid  --secret-string 'AC...'
aws secretsmanager create-secret --name arcfront/twilio-auth-token   --secret-string '...'
aws secretsmanager create-secret --name arcfront/elevenlabs-api-key  --secret-string '...'
aws secretsmanager create-secret --name arcfront/elevenlabs-voice-id --secret-string '...'
```
Generate the random values locally, and do not paste them into shell history.
Losing `encryption-key` makes every stored transcript unreadable. Back it up in a second secure
location, and never rotate it without a re-encryption job.

## 3. Image
```
aws ecr create-repository --repository-name arcfront-voice
aws ecr get-login-password | docker login --username AWS --password-stdin ACCOUNT_ID.dkr.ecr.REGION.amazonaws.com
docker build -t arcfront-voice:0.3.0 .
docker tag arcfront-voice:0.3.0 ACCOUNT_ID.dkr.ecr.REGION.amazonaws.com/arcfront-voice:0.3.0
docker push ACCOUNT_ID.dkr.ecr.REGION.amazonaws.com/arcfront-voice:0.3.0
```

## 4. Load balancer
- Internet-facing ALB with an HTTPS listener and an ACM certificate for `pilot.YOUR-DOMAIN`.
- Target group: port 8000, health check path `/health`, target type `ip`.
- **Idle timeout: 300 s or more.** Media streams are continuous, but a silent caller can still
  hit the default if the timeout is too short.
- Redirect HTTP to HTTPS. Twilio requires HTTPS for the webhook and WSS for the media stream.

## 5. Service
- ECS cluster, Fargate, desired count 2 across two AZs, in private subnets with
  `assignPublicIp=DISABLED`.
- Register `task-definition.json` after filling in the placeholders, then create the service with
  the ALB target group attached.
- Set the Twilio number's voice webhook to `https://pilot.YOUR-DOMAIN/twilio/voice`.

## 6. Google Cloud access from AWS (no stored keys)
1. Create a Workload Identity Pool with an AWS provider, and map the ECS task role to it.
2. Create a Google service account with `roles/aiplatform.user` on the project.
3. Allow the pool to impersonate that service account.
4. Ship the generated external-account credential config in the image and point
   `GOOGLE_APPLICATION_CREDENTIALS` at it. That file contains no secret.
Verify with a test call through `GeminiClient` before enabling live calls.

## 7. Go-live checks, in order
- `GET https://pilot.YOUR-DOMAIN/health` returns `"live_voice": true`.
- `GET /api/calls` without a token returns 401. With the token, it returns a list.
- A test call to the Twilio number reaches the greeting, and the transcript appears in the console.
- A test transfer sends the call to the staff line.
- Check CloudWatch for the speech-to-text event names and the audio-chunk format (see the caveat
  in `arcfront_voice/providers/stt_elevenlabs.py`). Fix the message fields if ElevenLabs rejects them.
