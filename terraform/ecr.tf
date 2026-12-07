resource "aws_ecr_repository" "app" {
  name         = "sow-tracker"
  force_delete = true
}

output "ecr_url" {
  value = aws_ecr_repository.app.repository_url
}