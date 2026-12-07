"""Check DeepSeek credentials and JSON generation with a synthetic classroom question."""
import json
import sys

from lol_coach.model_api import ModelAPI, ModelAPIError


def main():
    messages = [
        {'role': 'system', 'content': '用一句中文回答这个虚构练习，并原样返回给出的引用编号。'},
        {'role': 'user', 'content': '假设你是潘森，队友还在回城。现在能把他算作能马上接你控制的人吗？引用编号 example_recall。'},
    ]
    schema = {'type': 'object', 'properties': {'reply': {'type': 'string'}, 'ref': {'const': 'example_recall'}},
              'required': ['reply', 'ref'], 'additionalProperties': False}
    try:
        client = ModelAPI.from_env()
        usage = []
        answer = client.complete(messages, schema, usage=usage)
        if (set(answer) != {'reply', 'ref'} or answer['ref'] != 'example_recall'
                or not isinstance(answer['reply'], str) or not answer['reply'].strip()):
            raise ModelAPIError('云端有响应，但合成题的 JSON 或证据引用未通过校验。')
    except ModelAPIError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(dict(provider='deepseek', answer=answer, usage=usage), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
