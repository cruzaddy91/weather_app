# One image, two Lambda functions (S6). The API runs the default command; the pipeline function
# overrides it with weather_pipeline.job.handler in the CloudFormation template.
#
#   make image          build for arm64 (Graviton: about 20 percent cheaper per GB-second)
#   make image-smoke    run it locally under the Lambda runtime interface emulator
#
# The base is pinned by digest so a rebuild is reproducible. AWS republishes it with OS patches;
# refresh the digest deliberately (docker pull, docker image inspect) and rerun the gates.
FROM public.ecr.aws/lambda/python:3.15@sha256:ac30df198bd08da0d1ce31149181003242c24b35c6b97cb079ebc6ae4d4c601f

# Dependencies first, in their own layer: code edits do not reinstall them.
COPY api/requirements.txt /tmp/req/api/requirements.txt
COPY pipeline/requirements.txt /tmp/req/pipeline/requirements.txt
RUN pip install --no-cache-dir -r /tmp/req/pipeline/requirements.txt && rm -rf /tmp/req

COPY api/weather_api ${LAMBDA_TASK_ROOT}/weather_api
COPY model/weather_model ${LAMBDA_TASK_ROOT}/weather_model
COPY pipeline/weather_pipeline ${LAMBDA_TASK_ROOT}/weather_pipeline
COPY model/artifacts/gbm.joblib /opt/model/gbm.joblib

ENV MODEL_PATH=/opt/model/gbm.joblib \
    PYTHONDONTWRITEBYTECODE=1 \
    OMP_NUM_THREADS=1

CMD ["weather_api.main.handler"]
