#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sherpa-onnx/c-api/c-api.h"

static const SherpaOnnxOfflineRecognizer *make_recognizer(const char *tokens,
                                                          const char *model,
                                                          int threads) {
  SherpaOnnxOfflineRecognizerConfig c;
  memset(&c, 0, sizeof(c));
  c.feat_config.sample_rate = 16000;
  c.model_config.tokens = tokens;
  c.model_config.num_threads = threads;
  c.model_config.sense_voice.model = model;
  c.model_config.sense_voice.language = "zh";
  c.model_config.sense_voice.use_itn = 1;
  c.decoding_method = "greedy_search";
  return SherpaOnnxCreateOfflineRecognizer(&c);
}

int main(int argc, char **argv) {
  if (argc < 3) {
    fprintf(stderr, "usage: %s tokens.txt model.int8.onnx [threads]\n", argv[0]);
    return 1;
  }
  int threads = argc > 3 ? atoi(argv[3]) : 4;
  const SherpaOnnxOfflineRecognizer *rec =
      make_recognizer(argv[1], argv[2], threads);
  if (!rec) {
    fprintf(stderr, "recognizer init failed\n");
    return 1;
  }
  fprintf(stderr, "READY\n");

  char line[4096];
  while (fgets(line, sizeof(line), stdin)) {
    line[strcspn(line, "\r\n")] = 0;
    if (!line[0]) continue;
    if (!strcmp(line, "quit")) break;

    const SherpaOnnxWave *w = SherpaOnnxReadWave(line);
    if (!w) {
      printf("ERR\n");
      fflush(stdout);
      continue;
    }
    const SherpaOnnxOfflineStream *st = SherpaOnnxCreateOfflineStream(rec);
    SherpaOnnxAcceptWaveformOffline(st, w->sample_rate, w->samples, w->num_samples);
    SherpaOnnxDecodeOfflineStream(rec, st);
    const SherpaOnnxOfflineRecognizerResult *r =
        SherpaOnnxGetOfflineStreamResult(st);
    if (r && r->text)
      printf("%s\n", r->text);
    else
      printf("\n");
    fflush(stdout);
    if (r) SherpaOnnxDestroyOfflineRecognizerResult(r);
    SherpaOnnxDestroyOfflineStream(st);
    SherpaOnnxFreeWave(w);
  }
  SherpaOnnxDestroyOfflineRecognizer(rec);
  return 0;
}
