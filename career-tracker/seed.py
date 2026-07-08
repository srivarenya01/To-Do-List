#!/usr/bin/env python3
"""
Generates companies.csv : the seed list of career sites to crawl.

Each entry is (company, ats, token) where `token` is the company's board
identifier on that ATS. These are candidates -- crawl.py validates each one
live and simply skips any that 404 or return nothing, so an over-broad list is
fine and even desirable (invalid tokens cost one request and are dropped).

The scheduled routine GROWS this file over time (target: 10k+ companies). Add
new candidates to the lists below, or append rows directly to companies.csv.
"""
import csv, os

HERE = os.path.dirname(os.path.abspath(__file__))

# --- Greenhouse: the most widely used board API among tech companies ---
GREENHOUSE = """
stripe airbnb databricks coinbase dropbox robinhood doordash instacart gusto brex
plaid affirm chime roblox discord reddit pinterest twitch twilio cloudflare datadog
snowflakecomputing hashicorp confluent elastic mongodb gitlab samsara unity3d niantic
opensea chainalysis digitalocean fastly sumologic newrelic pagerduty okta 1password
sentry retool airtable notion figma canva grammarly asana benchling scaleai anthropic
cohere weaveworks temporaltechnologies cockroachlabs planetscale vercel netlify supabase
lyft flexport gopuff nuro cruise aurora zoox rivian lucidmotors faire whatnot ramp
mercury deel gitpod render clickhouse yugabyte redislabs neo4j starburst dremio imply
fivetran dbtlabs monte carlo hex census airbyte prefect dagster astronomer greatexpectations
segment amplitude mixpanel heap fullstory launchdarkly split statsig posthog
sourcegraph replit warp linear vanta drata securityscorecard snyk sysdig aquasecurity
wiz orca lacework hunters cybereason sentinelone crowdstrike abnormalsecurity tanium
expel huntress dragos claroty armis netskope zscaler cloudflaresecurity axonius jumpcloud
teleport hashicorpvault doppler infisical persona alloy socure unit0 modern treasury
checkr middesk clerk workos frontegg stytch descope ory hydra pomerium
verkada flock rippling justworks remote oyster papaya deel2 lattice culture amp 15five
gem greenhousesoftware ashbyhq lever2 rippling2 gustohr
airtable2 coda quip almanac tettra guru slab notion2
webflow framer bubble zapier make integromat tray workato mulesoft
twilio2 sendgrid mailgun postmark resend loops customerio braze iterable
algolia meilisearch typesense pinecone weaviate qdrant chroma milvus
huggingface runwayml stabilityai midjourney elevenlabs assemblyai deepgram
perplexityai character adept inflection mistral together anyscale modal banana
figma2 sketch invision abstract zeplin
gitlab2 sourcegraph2 codeberg gitea circleci travisci buildkite harness spacelift
env0 firefly cloudquality bridgecrew tenable rapid7 qualys
mongodb2 couchbase scylladb datastax influxdata timescale questdb
grafana chronosphere honeycomb lightstep new_relic dynatrace appdynamics
""".split()

# --- Ashby: fast-growing among newer startups ---
ASHBY = """
ramp linear vanta mercury deel posthog replit browserbase openai runway cursor
anysphere perplexity harvey clay decagon sierra glean writer typeface tome
notion2 loops resend cal.com trigger inngest railway fly upstash neon turso
supabase2 planetscale2 hex census airbyte hightouch fivetran2 dbt
watershed patch persefoni sylvera pachama
gecko robotics figure applied intuition physical intelligence skild
mistralai2 contextual reka essential together2 baseten fireworks octoml
zip navan brex2 pilot puzzle ramp2 mercury2 column unit modern
whatnot2 faire2 flexport2 wander pacaso landing
"""

ASHBY = ASHBY.split()

# --- Lever: still used by a range of companies ---
LEVER = """
netflix plaid brex spotify eventbrite yelp nutanix box quora shutterstock
kickstarter mux vimeo patreon buffer doximity nerdwallet creditkarma
attentive ro capsule cityblock devoted included health cerebral
upstart lendingclub sofi dave moneylion chime2
hopper lyft2 getir gorillas flink jokr
allbirds warby glossier away casper harrys hims ro2
"""
LEVER = LEVER.split()

# --- Workable / SmartRecruiters / Recruitee: broader coverage, non-US friendly ---
WORKABLE = "swile qonto pennylane spendesk aircall payfit alan doctolib".split()
SMARTRECRUITERS = "bosch visa ubisoft skyscanner square".split()
RECRUITEE = "recruitee toptal".split()


def title(slug):
    return slug.replace("-", " ").replace("2", "").replace("3", "").strip().title()


def main():
    seen = set()
    rows = []
    for ats, toks in [("greenhouse", GREENHOUSE), ("ashby", ASHBY), ("lever", LEVER),
                      ("workable", WORKABLE), ("smartrecruiters", SMARTRECRUITERS),
                      ("recruitee", RECRUITEE)]:
        for t in toks:
            t = t.strip()
            if not t or (ats, t) in seen:
                continue
            seen.add((ats, t))
            rows.append({"company": title(t), "ats": ats, "token": t})
    out = os.path.join(HERE, "companies.csv")
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["company", "ats", "token"])
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} candidate companies to {out}")


if __name__ == "__main__":
    main()
