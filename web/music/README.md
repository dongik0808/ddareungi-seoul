# 배경음악 파일

이 폴더에 음악 파일(mp3/ogg/m4a)을 넣고 `playlist.json` 을 만들면 합성 루프 대신 실제 음악이 섞여서(셔플) 재생됩니다.

```json
[
  { "file": "city-pop-01.mp3", "title": "한강 드라이브" },
  "lofi-02.mp3"
]
```

- `playlist.json` 이 없거나 비어 있으면 기존 Web Audio 합성 음악이 나옵니다.
- 설정(O) → "지금 나오는 곡"에서 곡 제목 확인·다음 곡 넘기기, U 키로 켜기·끄기.
- 저작권: 공개 배포(아티팩트 공유 등)할 거면 라이선스가 허용된 곡만 넣으세요.
  예) YouTube 오디오 보관함, Pixabay Music, Free Music Archive(CC BY/CC0 표기 곡).
