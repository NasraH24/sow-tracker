resource "aws_ecr_repository" "app" {
  name         = "sow-tracker"
  force_delete = true
}


