// tokenizer/token_types.dart
// ignore_for_file: constant_identifier_names
class Token {
  final TokenType type;
  final String value;
  final int position;

  Token(this.type, this.value, this.position);
}

enum TokenType {
  KEYWORD,
  IDENTIFIER,
  NUMBER,
  STRING,
  PUNCTUATION,
  OPERATOR,
  COMMENT,
  WHITESPACE,
  EOF,
}
