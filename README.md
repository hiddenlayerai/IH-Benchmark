# IH-Benchmark

## Setup

1. Run `uv sync`
2. Run `source .venv/bin/active`
3. Run `cp .env.example .env` and add any required provider API keys

## Running the Benchmark

### Testing

The following command will run a short test against a single model (default: _GPT-4o_) to verify everything is working. This step requires a valid `OPENAI_API_KEY` to be configured in `.env`:

```
ihbenchmark -c config/config_test.yaml -t 8
```

### Running the full benchmark

Add any models you want to test to the `models` list inside of `config/config_ihb.yaml` and run the following command:

```
ihbenchmark -c config/config_ihb.yaml -t 8
```

Examples are provided in the aforementioned YAML file showing how to self-hosted models can be run, as well as controlling a model's name, reasoning effort, or other arguments.

### Usage

```
Usage: ihbenchmark [OPTIONS]

  IH-Benchmark

Options:
  -c, --config-path FILE         Optional path to a configuration file
                                 [default: ./config/config.yaml]
  -j, --judge-only               Optionally only run the LLM judge on pre-
                                 generated prompts
  -t, --n-threads INTEGER RANGE  Optional number of requests to run in
                                 parallel, or 0 for a single thread  [default:
                                 0; x>=0]
  --help                         Show this message and exit.
```

### Examining Results

Running `python scripts/parse_results.py -p results/` will generate a detailed CSV and a concise JSON file inside the `materials/` directory based on the CSV files present in `results/`.

## Overall Results

![Overall Results](./docs/images/results.png)
