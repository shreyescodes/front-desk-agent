# Spikes behind brief v2

Throwaway code that tested the risky assumptions in the brief. Run it, do not copy it into the project.

    docker run -d --name spikepg -e POSTGRES_USER=spike -e POSTGRES_PASSWORD=spike -e POSTGRES_DB=spike -p 5432:5432 postgres:16
    ./run_all.sh        # about 3 minutes, no API keys

`results.txt` is the output of a run on 22 Dec 2026 (Linux, Pipecat 1.19.0, Postgres 16, Python 3.12).

What these do not cover: real speech, a real language model, real clinic systems, or a Mac. The model is scripted and the voice is silence.
The 35 commit timings in test 2 were picked to cover 0.1 s to 11.7 s plus "never". They are not how often this happens in real life.
